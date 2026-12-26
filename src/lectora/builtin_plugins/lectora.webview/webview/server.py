# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Web 宿主：HTTP 服务、浏览器授权、页面挂载与通用 URI 网关。"""
from __future__ import annotations

import json
import mimetypes
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import IO, Any, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

from lectora.components.plugin.contribution import KIND_PAGE
from lectora.components.plugin.component import PluginRegistryComponent
from lectora.components.plugin.ui import page_to_dict, panel_to_dict
from lectora.components.resource.uri import Parser
from lectora.components.security import RenewPolicy, TokenLike, TokenStr
from lectora.core.session import Session
from lectora.facade import (Facade, FacadeError, FacadeUnauthenticated,
                            FacadeUnauthorized)
from lectora.typecheck import FreeDict
from lectora.utils.console import get_logger
from lectora.utils.json_file import JsonFile

from .auth import (AUTH_GATE, _AUTH_CLIENT_RE, auth_groups, auth_menu,
                   cookie_max_age, permission_lines, resolve_permissions)
from .http_util import (CLIENT_GONE, COOKIE_NAME, _as_dict, _err_info,
                        _http_status, _is_svg, _json_safe, _read_cookie,
                        _set_cookie_header)
from .settings import WebviewSettings

_log = get_logger("webview.server")

SHELL_PAGE = "lectora.webview:shell"
GATEWAY_HEADER = "X-Requested-With"
GATEWAY_HEADER_VALUE = "LectoraWebview"


def sanitize_gateway_params(uri: str, params: FreeDict,
                            output_dir: Optional[Path]) -> FreeDict:
    """浏览器不得指定 copy_to；导出任务只能复制到服务端配置的目录。"""
    clean = {k: v for k, v in params.items()
             if k not in ("copy_to", "token")}
    if output_dir and uri.startswith("get://task/create/"):
        clean["copy_to"] = str(output_dir)
    return clean


def _is_public_read_uri(uri: str) -> bool:
    """可直接由 <img> 等导航发起的只读 URI（无法带自定义请求头）。"""
    try:
        parsed = Parser.parse(uri)
    except Exception:
        return False
    if parsed.origin_type not in ("assets", "content"):
        return False
    if parsed.runner not in ("get", "read", "library", "json", "url-bases"):
        return False
    return not _is_mutating_uri(uri)


def _is_mutating_uri(uri: str) -> bool:
    """GUI 网关的 GET 只读边界：写操作必须走 POST。"""
    try:
        parsed = Parser.parse(uri)
    except Exception:
        return False
    if parsed.runner == "open":
        return True
    segs = [s for s in parsed.path.strip("/").split("/") if s]
    if parsed.origin_type == "task":
        return bool(segs and segs[0] in ("create", "cancel", "delete"))
    if parsed.origin_type == "security":
        return bool(segs[:1] == ["tokens"] and len(segs) > 1
                    and segs[1] in ("derive", "revoke", "renew", "prune"))
    if parsed.origin_type == "contribution":
        return bool(segs[:2] and segs[0] == "dynamic"
                    and len(segs) > 1 and segs[1] in ("new", "remove"))
    return False


class ExportServer(ThreadingHTTPServer):
    daemon_threads = True

    settings: WebviewSettings
    parent_token: Optional[TokenLike]
    output_dir: Optional[Path]
    session: Session

    def __init__(self, addr: tuple[str, int], *, session: Session,
                 settings: WebviewSettings,
                 parent_token: Optional[TokenLike] = None,
                 output_dir: Optional[Path] = None) -> None:
        self.session = session
        self.settings = settings
        self.parent_token = parent_token
        self.output_dir = output_dir
        super().__init__(addr, ExportHandler)

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


class ExportHandler(BaseHTTPRequestHandler):
    server: ExportServer  # type: ignore[assignment]

    _head_only: bool = False

    def log_message(self, format: str, *args: Any) -> None:
        pass

    # ------------------------------------------------------------------ #
    # 基础响应
    # ------------------------------------------------------------------ #

    def _put_body(self, code: int, data: bytes, ctype: str, *,
                  download_name: Optional[str] = None,
                  cache: str = "no-store", sandbox: bool = True) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        if sandbox:
            self.send_header("Content-Security-Policy", "sandbox")
        if download_name:
            self.send_header(
                "Content-Disposition",
                f"attachment; filename*=UTF-8''{quote(download_name)}")
        self.end_headers()
        if self._head_only:
            return
        self.wfile.write(data)

    def _send(self, code: int, body: bytes,
              ctype: str = "application/json; charset=utf-8",
              cache: str = "no-store") -> None:
        self._put_body(code, body, ctype, cache=cache, sandbox=False)

    def _json(self, obj: Any, code: int = 200) -> None:
        try:
            text = json.dumps(obj, ensure_ascii=False, default=str)
        except Exception:
            text = json.dumps(_json_safe(obj), ensure_ascii=False)
        self._send(code, text.encode("utf-8"))

    def _err(self, msg: str, code: int = 400) -> None:
        self._json({"error": msg}, code)

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _token(self) -> Optional[TokenLike]:
        return TokenStr.of(_read_cookie(self, COOKIE_NAME))

    def _registry(self) -> Any:
        return self.server.session.get[PluginRegistryComponent]()

    def _token_covers(self, permissions: tuple[str, ...]) -> bool:
        tok = self._token()
        if tok is None:
            return False
        try:
            tokens = Facade(tok).tokens
            tokens.query_self()
            return not permissions or bool(tokens.covers_self(list(permissions)))
        except FacadeError:
            return False

    def _require_gateway_header(self) -> bool:
        return self.headers.get(GATEWAY_HEADER) == GATEWAY_HEADER_VALUE

    # ------------------------------------------------------------------ #
    # 流式响应
    # ------------------------------------------------------------------ #

    def _stream_start(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type",
                         "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _stream_line(self, obj: Any, *, flush: bool = True) -> None:
        line = json.dumps(obj, ensure_ascii=False, default=str) + "\n"
        self.wfile.write(line.encode("utf-8"))
        if flush:
            self.wfile.flush()

    def _stream_end(self) -> None:
        self.wfile.flush()
        self.close_connection = True

    def _stream_items(self, stream: Any) -> None:
        try:
            self._stream_start()
            total = getattr(stream, "total", None)
            self._stream_line({"total": total})
            pending = 0
            last_flush = time.monotonic()
            first_item = True

            def _emit(obj: Any) -> None:
                nonlocal pending, last_flush, first_item
                self._stream_line(obj, flush=False)
                pending += 1
                now = time.monotonic()
                if first_item or pending >= 64 or now - last_flush >= 0.05:
                    self.wfile.flush()
                    pending = 0
                    last_flush = now
                    first_item = False

            for item in stream.items:
                _emit(_json_safe(item))
            if total is None:
                _emit({"total": int(getattr(stream, "count", 0))})
            _emit({"done": True})
            if pending:
                self.wfile.flush()
            self._stream_end()
        except CLIENT_GONE as e:
            _log.debug("客户端断开流式响应 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001
            _log.exception("流式响应异常 path=%s: %s", self.path, e)
            try:
                self._stream_line({"error": "服务端内部错误"})
            except Exception:  # noqa: BLE001
                pass

    def _serve_io(self, f: IO[bytes],
                  download_name: Optional[str] = None) -> None:
        name = Path(getattr(f, "name", "") or download_name or "file").name
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        try:
            f.seek(0, 2)
            size = f.tell()
            f.seek(0)
        except (AttributeError, OSError, ValueError):
            size = None
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if size is not None:
            self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "sandbox")
        if download_name or _is_svg(name, ctype):
            self.send_header(
                "Content-Disposition",
                f"attachment; filename*=UTF-8''"
                f"{quote(download_name or name)}")
        self.end_headers()
        if self._head_only:
            return
        try:
            while True:
                chunk = f.read(1 << 16)
                if not chunk:
                    break
                self.wfile.write(chunk)
            self.wfile.flush()
        except CLIENT_GONE:
            _log.debug("客户端断开文件传输 path=%s", self.path)

    # ------------------------------------------------------------------ #
    # 请求体
    # ------------------------------------------------------------------ #

    def _read_json_body(self, *, limit: int = 4 * 1024 * 1024) -> FreeDict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return {}
        if length <= 0 or length > limit:
            return {}
        try:
            raw = self.rfile.read(length).decode("utf-8")
            obj = json.loads(raw or "{}")
        except Exception as e:  # noqa: BLE001
            _log.debug("请求体解析失败: %s", e)
            return {}
        return _as_dict(obj)

    # ------------------------------------------------------------------ #
    # 页面与 UI 元数据
    # ------------------------------------------------------------------ #

    def _get_root(self) -> None:
        self._redirect(f"/app/{SHELL_PAGE.replace(':', '/')}/")

    def _get_app(self, path: str) -> None:
        prefix = "/app/"
        tail = path[len(prefix):]
        parts = tail.split("/", 2)
        if len(parts) < 2 or not parts[0] or not parts[1]:
            return self._err("页面不存在", 404)
        ns, name = parts[0], parts[1]
        rest = parts[2] if len(parts) > 2 else ""
        qualified = f"{ns}:{name}"
        registry = self._registry()
        try:
            contribution = registry.contributions.resolve(KIND_PAGE, qualified)
            spec = contribution.data
            if qualified != SHELL_PAGE and not self._token_covers(
                    tuple(getattr(spec, "permissions", ()) or ())):
                return self._err("未授权访问该页面", 403)
            if not rest:
                data = registry.read_page_asset(qualified, "")
                served = spec.entry
            else:
                try:
                    data = registry.read_page_asset(qualified, rest)
                    served = rest
                except FileNotFoundError:
                    if "." in rest.rsplit("/", 1)[-1]:
                        return self._err("资源不存在", 404)
                    data = registry.read_page_asset(qualified, "")
                    served = spec.entry
        except (ValueError, PermissionError):
            return self._err("页面不可用", 403)
        except Exception as e:  # noqa: BLE001
            _log.debug("页面资源读取失败 %s: %s", qualified, e)
            return self._err("页面不存在", 404)

        ctype = mimetypes.guess_type(served)[0] or "text/plain; charset=utf-8"
        if ctype.startswith("text/") and "charset" not in ctype:
            ctype += "; charset=utf-8"
        cache = ("public, max-age=31536000, immutable"
                 if rest.startswith("assets/") else "no-cache")
        download = served.rsplit("/", 1)[-1] if _is_svg(served, ctype) else None
        self._put_body(200, data, ctype, cache=cache, sandbox=False,
                       download_name=download)

    def _get_ui(self) -> None:
        registry = self._registry()
        pages: list[FreeDict] = []
        for c in registry.pages:
            spec = c.data
            perms = tuple(getattr(spec, "permissions", ()) or ())
            if not self._token_covers(perms):
                continue
            view = page_to_dict(spec)
            view["id"] = c.ident.qualified
            view["namespace"] = c.ident.namespace
            view["name"] = c.ident.name
            view["url"] = f"/app/{c.ident.namespace}/{c.ident.name}/"
            pages.append(view)
        pages.sort(key=lambda p: (int(p.get("order", 100)), str(p["id"])))
        panels: list[FreeDict] = []
        for c in registry.panels:
            spec = c.data
            perms = tuple(getattr(spec, "permissions", ()) or ())
            if not self._token_covers(perms):
                continue
            view = panel_to_dict(spec)
            view["id"] = c.ident.qualified
            view["namespace"] = c.ident.namespace
            view["name"] = c.ident.name
            panels.append(view)
        panels.sort(key=lambda p: (int(p.get("order", 100)), str(p["id"])))
        self._json({
            "shell": f"/app/{SHELL_PAGE.replace(':', '/')}/",
            "pages": pages,
            "panels": panels,
        })

    # ------------------------------------------------------------------ #
    # 通用 URI 网关
    # ------------------------------------------------------------------ #

    def _send_uri_result(self, uri: str, params: FreeDict) -> None:
        if not uri:
            return self._err("缺少 uri", 400)
        params = sanitize_gateway_params(
            uri, params, self.server.output_dir)
        resp = Facade(self._token()).invoke(uri, **params)
        if not resp.ok:
            code, msg = _err_info(resp)
            return self._err(msg or "请求失败", _http_status(code))
        kind = resp.kind
        data = resp.data
        if kind == "stream":
            return self._stream_items(data)
        if kind == "open":
            return self._serve_io(data)
        if isinstance(data, JsonFile):
            data = data.data
        self._json({"kind": kind, "data": data})

    def _get_uri(self, qs: dict[str, list[str]]) -> None:
        uri = (qs.get("uri") or [""])[0]
        if not self._require_gateway_header() and not _is_public_read_uri(uri):
            return self._err("缺少请求来源标识", 403)
        if _is_mutating_uri(uri):
            return self._err("该 URI 需要 POST", 405)
        params = {k: v[0] for k, v in qs.items() if k != "uri" and v}
        self._send_uri_result(uri, params)

    def _post_uri(self) -> None:
        if not self._require_gateway_header():
            return self._err("缺少请求来源标识", 403)
        payload = self._read_json_body()
        uri = str(payload.get("uri") or "").strip()
        raw_params = payload.get("params")
        if raw_params is None:
            params: FreeDict = {}
        elif isinstance(raw_params, dict):
            params = raw_params
        else:
            return self._err("params 必须是对象", 400)
        self._send_uri_result(uri, params)

    # ------------------------------------------------------------------ #
    # 浏览器授权
    # ------------------------------------------------------------------ #

    def _auth_groups(self) -> dict[str, dict[str, Any]]:
        return auth_groups(self.server.settings)

    def _get_auth_check(self) -> None:
        try:
            Facade(self._token()).tokens.query_self()
        except (FacadeUnauthenticated, FacadeUnauthorized):
            return self._json({"authed": False})
        except FacadeError:
            return self._json({"authed": True})
        self._json({"authed": True})

    def _get_auth_info(self) -> None:
        try:
            info = Facade(self._token()).tokens.query_self()
        except FacadeError:
            return self._json({"authorized": False})
        renew = info["renew"]
        self._json({
            "authorized": True,
            "kind": info["kind"],
            "name": info["name"],
            "permissions": [str(p) for p in info["permissions"]],
            "issued_at": info["issued_at"],
            "expires_at": info["expires_at"],
            "renew": {
                "allowed": bool(renew["allowed"]),
                "max_duration": float(renew["max_duration"] or 0.0),
                "max_expires_at": float(renew["max_expires_at"] or 0.0),
            },
        })

    def _get_auth_covers(self, qs: dict[str, list[str]]) -> None:
        perms = [p.strip()
                 for p in (qs.get("permissions") or [""])[0].split(",")
                 if p.strip()]
        if not perms:
            return self._err("缺少 permissions 参数", 400)
        try:
            covered = Facade(self._token()).tokens.covers_self(perms)
        except FacadeUnauthenticated:
            return self._json({"covered": False})
        except FacadeError as e:
            return self._err(e.message or "覆盖判定不可用",
                             _http_status(e.code))
        self._json({"covered": covered})

    def _get_auth_permissions(self) -> None:
        groups = self._auth_groups()
        self._json({
            "groups": auth_menu(groups),
            "asking_code": {
                "length": self.server.settings.auth.asking_code_length,
            },
        })

    def _post_auth_request(self) -> None:
        payload = self._read_json_body()
        settings = self.server.settings
        groups = self._auth_groups()
        code_len = settings.auth.asking_code_length
        code = str(payload.get("code") or "")
        if code_len > 0:
            if not re.fullmatch(rf"\d{{{code_len}}}", code):
                return self._err(f"缺少有效的 {code_len} 位核对码", 400)
        else:
            code = ""
        client = str(payload.get("client_id") or "")
        if not _AUTH_CLIENT_RE.fullmatch(client):
            client = ""
        raw = payload.get("groups")
        if raw is None:
            ids: tuple[str, ...] = tuple(
                gid for gid, g in groups.items()
                if str(g.get("type") or "") in ("required", "default"))
        elif isinstance(raw, list):
            ids = tuple(str(x) for x in raw)
        else:
            return self._err("groups 必须是字符串列表", 400)
        picked, permissions = resolve_permissions(ids, groups)
        if not permissions:
            return self._err("未勾选任何有效权限组", 400)
        ttl = settings.auth.token_ttl
        max_ttl = settings.auth.token_max_ttl
        renew = None
        if ttl > 0:
            renew = RenewPolicy(
                allowed=True, max_duration=float(ttl),
                max_expires_at=(time.time() + max_ttl if max_ttl > 0 else 0.0))
        token = AUTH_GATE.decide(
            permissions, permission_lines(picked, groups, ttl, max_ttl),
            code=code, client_id=client,
            parent=self.server.parent_token,
            ttl=(float(ttl) or None), renew=renew,
            code_len=code_len, shown=settings.auth.asking_code_shown)
        if not token:
            return self._err("用户拒绝授权", 403)
        body = json.dumps({"ok": True, "groups": list(picked)},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie",
                         _set_cookie_header(str(token),
                                            cookie_max_age(settings)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not self._head_only:
            self.wfile.write(body)

    def _post_auth_renew(self) -> None:
        try:
            data = Facade(self._token()).tokens.renew_self()
        except FacadeError as e:
            return self._err(e.message or "续期失败",
                             _http_status(e.code, default=403))
        body = json.dumps({"ok": True, "expires_at": data["expires_at"]},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _post_auth_revoke(self) -> None:
        try:
            revoked = Facade(self._token()).tokens.revoke_self()
        except FacadeError as e:
            return self._err(e.message or "撤销失败", _http_status(e.code))
        body = json.dumps({"ok": True, "revoked": revoked},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", _set_cookie_header("", 0))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # ------------------------------------------------------------------ #
    # 路由
    # ------------------------------------------------------------------ #

    _GET_ROUTES = {
        "/": "_get_root",
        "/index.html": "_get_root",
        "/api/ui": "_get_ui",
        "/api/uri": "_get_uri",
        "/api/auth/check": "_get_auth_check",
        "/api/auth/info": "_get_auth_info",
        "/api/auth/covers": "_get_auth_covers",
        "/api/auth/permissions": "_get_auth_permissions",
    }
    _POST_ROUTES = {
        "/api/uri": "_post_uri",
        "/api/auth/request": "_post_auth_request",
        "/api/auth/renew": "_post_auth_renew",
        "/api/auth/revoke": "_post_auth_revoke",
    }

    def _dispatch_get(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        if path.startswith("/app/"):
            return self._get_app(path)
        name = self._GET_ROUTES.get(path)
        if name is None:
            return self._err("Not Found", 404)
        handler = getattr(self, name)
        if path == "/api/uri":
            handler(qs)
        elif path in ("/api/auth/covers",):
            handler(qs)
        else:
            handler()

    def _dispatch_post(self) -> None:
        path = unquote(urlparse(self.path).path)
        name = self._POST_ROUTES.get(path)
        if name is None:
            return self._err("Not Found", 404)
        getattr(self, name)()

    def _fail_response(self, msg: str = "服务端内部错误",
                       code: int = 500) -> None:
        try:
            self._err(msg, code)
        except Exception as e:  # noqa: BLE001
            _log.debug("兜底响应发送失败: %s", e)

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._dispatch_get()
        except FacadeError as e:
            self._fail_response(e.message or "请求失败", _http_status(e.code))
        except CLIENT_GONE as e:
            _log.debug("客户端断开 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001
            _log.exception("do_GET 异常 path=%s: %s", self.path, e)
            self._fail_response()

    def do_HEAD(self) -> None:  # noqa: N802
        path = unquote(urlparse(self.path).path)
        if not (path in ("/", "/index.html") or path.startswith("/app/")):
            self.send_response(405)
            self.send_header("Allow", "GET")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._dispatch_post()
        except FacadeError as e:
            self._fail_response(e.message or "请求失败", _http_status(e.code))
        except CLIENT_GONE as e:
            _log.debug("客户端断开 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001
            _log.exception("do_POST 异常 path=%s: %s", self.path, e)
            self._fail_response()


def _open_url(url: str) -> None:
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def serve(session: Session, token: TokenLike | None,
          settings: WebviewSettings, host: Optional[str] = None,
          port: Optional[int] = None, open_browser: bool = False,
          output_dir: Optional[str | Path] = None) -> None:
    """阻塞运行 Web 服务器。Ctrl+C 停止。"""
    bind_host = host or settings.host
    bind_port = port if port is not None else settings.port
    out = (Path(output_dir).expanduser().resolve()
           if output_dir else (Path(settings.output_dir).expanduser().resolve()
                               if settings.output_dir else None))
    from lectora.components.task.component import TaskComponent
    from lectora.utils.console import console

    manager = session.get[TaskComponent]().value
    manager.cleanup(force_sweep=True)
    manager.start_sweeper()
    server = ExportServer((bind_host, bind_port), session=session,
                          settings=settings, parent_token=token,
                          output_dir=out)
    url = server.url
    console.print(f"\n  [green]本地阅读器已启动[/green]: {url}"
                  f"  [dim]（Ctrl+C 停止）[/dim]\n")
    if open_browser:
        threading.Timer(0.8, lambda: _open_url(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        console.print("\n[dim]已停止。[/dim]")
    finally:
        server.server_close()


__all__ = ["ExportHandler", "ExportServer", "SHELL_PAGE", "serve"]
