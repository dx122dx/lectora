# -*- coding: utf-8 -*-
"""Web 浏览与导出服务器（标准库实现，零第三方依赖）。"""
from __future__ import annotations

import html as html_lib
import json
import mimetypes
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

from ..content.library import (ChildrenStream, Library, SearchHit,
                              SearchStream, TreeNode)
from ..core.console import get_logger
from ..core.paths import is_contained, is_valid_filename, is_valid_rel_path
from ..core.types import ExportTarget
from ..resource.types import ERROR_CODE_UNAUTHENTICATED, Chapter, ErrorInfo
from ..resource.uri import Parser
from ..security import RenewPolicy, TokenLike, TokenStr
from ..typecheck import check_meta, check_out, typecheck_enabled
from ..core.session import Session
from .assets import _collect_internal_uris, _warm_internal_uris
from .auth import (_AUTH_CLIENT_RE, _AUTH_GATE, _AUTH_PROBE, _auth_code_len,
                   _auth_code_shown, _auth_cookie_max_age, _auth_groups,
                   _auth_menu, _auth_token_max_ttl, _auth_token_ttl,
                   _permission_lines, _resolve_permissions)
from .contracts import AuthRequest, ExportRequest
from .formats import _formats_view
from .http_util import (_CLIENT_GONE, _COOKIE_NAME, _err_info, _http_status,
                        _is_auth_error, _is_svg, _json_safe, _qint,
                        _read_cookie, _set_cookie_header)

_log = get_logger("webview")


_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_INDEX_CACHE: dict = {"mtime": None, "stamp": None, "text": ""}


_STATIC_REF_RE = re.compile(r"/static/([A-Za-z0-9_.\-]+)")


def _static_stamp() -> int:
    """static/ 三件套的最新 mtime（首页缓存指纹：任一文件变都要重新生成）。"""
    stamp = 0
    for name in ("index.html", "app.js", "style.css"):
        try:
            stamp = max(stamp, (_STATIC_DIR / name).stat().st_mtime_ns)
        except OSError:
            continue
    return stamp


def _versioned_index(text: str) -> str:
    """给 ``/static/xxx`` 引用加 ``?v=<mtime>``：文件一改 URL 就变。

    否则长期开着的标签页 / 浏览器缓存会「旧 app.js 配新 index.html」（或
    反之），表现为面板打开了却内容空白这类极难查的错配。带上版本号后，
    每次刷新都按当前文件取用，天然不会错配。
    """
    def repl(m: "re.Match[str]") -> str:
        rel = m.group(1)
        try:
            v = int((_STATIC_DIR / rel).stat().st_mtime_ns)
        except OSError:
            return m.group(0)
        return f"/static/{rel}?v={v}"

    return _STATIC_REF_RE.sub(repl, text)


def _index_page() -> str:
    """读取静态首页；读不到时返回可读的错误页，不裸抛。"""
    p = _STATIC_DIR / "index.html"
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        _log.error("静态首页不可读：%s", p)
        return "<!DOCTYPE html><meta charset=utf-8><title>reader</title>" \
               "<p>静态资源缺失：static/index.html 不可读"
    stamp = _static_stamp()
    try:
        if _INDEX_CACHE["mtime"] != mt or _INDEX_CACHE.get("stamp") != stamp:
            _INDEX_CACHE["text"] = _versioned_index(
                p.read_text(encoding="utf-8"))
            _INDEX_CACHE["mtime"] = mt
            _INDEX_CACHE["stamp"] = stamp
    except (OSError, UnicodeDecodeError) as e:
        _log.error("静态首页读取失败：%s", e)
        return "<!DOCTYPE html><meta charset=utf-8><title>reader</title>" \
               f"<p>静态资源读取失败：{html_lib.escape(str(e))}"
    return _INDEX_CACHE["text"]


class ExportServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, library: Library, tasks_dir: Path,
                 output_dir: Optional[Path] = None) -> None:
        self.library = library
        self.tasks_dir = tasks_dir
        self.output_dir = output_dir
        super().__init__(addr, ExportHandler)

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


class ExportHandler(BaseHTTPRequestHandler):
    server: ExportServer  # pyright: ignore[reportIncompatibleVariableOverride]

    # 任务 id / 产物文件名 / rel 路径的合法性统一在 ``core.paths``：
    # 只禁**危险**字符（分隔符 / Windows 非法字符 / 控制字符）——中文书名里的
    # ·（）《》 等标点是正常文件名。`\w` 白名单会把它们判成"路径不合法"
    # → 403 / 静默丢弃。`..` 由 _safe_rel 与 VFS._abs 另行拦截。

    # HEAD 复用 GET 的路由，只把响应体丢掉（见 do_HEAD / _put_body）
    _head_only: bool = False

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _put_body(self, code: int, data: bytes, ctype: str, *,
                  download_name: Optional[str] = None,
                  cache: str = "no-store",
                  sandbox: bool = True) -> None:
        """发响应体 + 安全头。

        - ``X-Content-Type-Options: nosniff``：禁止浏览器 MIME 嗅探改判类型；
        - ``Content-Security-Policy: sandbox``：内容作为**文档**打开时以沙箱
          渲染，任何脚本都拿不到权限 —— HTML 首页不能加（会把 SPA 自己的
          脚本一并禁掉），由调用方显式关闭；
        - SVG 一律 ``Content-Disposition: attachment``：``<img>`` 内联显示
          不受影响，但直接导航会被下载 —— 同源存储型 XSS 因此消除。
        """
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
        if self._head_only:              # HEAD：只回头部（Content-Length 照给）
            return
        self.wfile.write(data)

    def _send(self, code: int, body: bytes,
              ctype: str = "application/json; charset=utf-8") -> None:
        # JSON / HTML 文档走这里：加 nosniff，但不沙箱化（SPA 要跑自己的 JS）
        self._put_body(code, body, ctype, sandbox=False)

    def _send_static(self, rel: str) -> None:
        fp = (_STATIC_DIR / rel).resolve()
        if not fp.is_file() or not is_contained(fp, _STATIC_DIR):
            self._json({"error": "not found"}, code=404)
            return
        ctype = {
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
        }.get(fp.suffix, "application/octet-stream")
        try:
            body = fp.read_bytes()
        except OSError as e:                       # 不裸抛
            _log.error("静态资源读取失败 %s: %s", fp, e)
            self._err("静态资源不可读", 404)
            return
        self._put_body(200, body, ctype, cache="no-cache",
                       download_name=fp.name if _is_svg(fp.name, ctype)
                       else None)

    def _json(self, obj: Any, code: int = 200) -> None:
        try:
            text = json.dumps(obj, ensure_ascii=False, default=str)
        except Exception:
            text = json.dumps(_json_safe(obj), ensure_ascii=False)
        self._send(code, text.encode("utf-8"))

    def _err(self, msg: str, code: int = 400) -> None:
        self._json({"error": msg}, code)

    # ---- NDJSON 流式通道（先 resolve 鉴权，成功后才写第一字节） ---- #

    def _stream_start(self) -> None:
        """开始流式响应（NDJSON，逐行 flush）。

        全仓未设 ``protocol_version``（默认 HTTP/1.0）：**不写
        Content-Length**，消息体由关闭连接界定（``Connection: close``）。
        若将来有人改成 HTTP/1.1，必须同时改 chunked，否则响应无法结束。
        """
        self.send_response(200)
        self.send_header("Content-Type",
                         "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _stream_line(self, obj: Any) -> None:
        """写一行 NDJSON 并 flush（断开由调用方按 ``_CLIENT_GONE`` 兜底）。"""
        line = json.dumps(obj, ensure_ascii=False, default=str) + "\n"
        self.wfile.write(line.encode("utf-8"))
        self.wfile.flush()

    def _stream_end(self) -> None:
        """流收尾：置关闭标记（无 Content-Length，由关闭界定消息体）。"""
        self.wfile.flush()
        self.close_connection = True

    def _stream_items(self, stream, *, head: Optional[dict] = None,
                      item_type: Any = None) -> None:
        """把惰性条目流写成 NDJSON：``head``（可选）→ 逐条 → ``{"done": true}``。

        - 鉴权已在 ``resolve`` 内完成，**通过后才走到这里**；
        - typecheck 模式逐条校验 ``item_type``（热路径免检，保护首屏）；
        - 中途异常只能追加 ``{"error": …}`` 行（状态码已发出）；
        - 客户端断开按 ``_CLIENT_GONE`` 吞掉并记 DEBUG，不刷屏。
        """
        try:
            self._stream_start()
            if head is not None:
                self._stream_line(head)
            check = typecheck_enabled()
            for item in stream.items:
                if check and item_type is not None:
                    check_out(item, item_type, where="stream/item")
                self._stream_line(item)
            self._stream_line({"done": True})
            self._stream_end()
        except _CLIENT_GONE as e:
            _log.debug("客户端断开流式响应 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001（已写字节，只能报错误行）
            _log.exception("流式响应异常 path=%s: %s", self.path, e)
            try:
                self._stream_line({"error": "服务端内部错误"})
            except Exception:  # noqa: BLE001
                pass

    def _reply(self, resp, *, not_found: str = "资源不存在") -> bool:
        """``Response`` → HTTP；已回完错误码时返回 ``False``。

        handler **不做任何授权判定**：只按 ``resp.data["code"]`` 翻译
        状态码（``unauthorized`` → 401，``malformed``/``unsupported``
        → 400，``internal`` → 500，其余 → 404）。
        """
        if resp.ok:
            return True
        code, msg = _err_info(resp)
        # 出参错误契约校验（固定 ErrorInfo，严格；失败只记录、不改响应）
        if isinstance(resp.data, dict):
            check_out(resp.data, ErrorInfo, where="reply/error")
        self._err(msg or not_found, _http_status(code))
        return False

    def _token(self) -> Optional[TokenLike]:
        """本次请求的**调用者身份** = cookie 里的 token（缺失 / 非法 → None）。

        handler **不构造 ctx**：环境由 core 层的 AppContext 提供，这里只
        把「谁在请求」交给 resolve，并负责**文本边界**：cookie 裸串经
        ``TokenStr.of`` 转成 token 类型（这是唯一的 str → token 入口）。
        鉴权仍是 ``UriRegistry.resolve`` 内部的 ``SecurityManager.check``
        —— 唯一鉴权点。
        """
        return TokenStr.of(_read_cookie(self, _COOKIE_NAME))

    def _serve_io(self, f, download_name: Optional[str] = None) -> None:
        """从已打开的 IO **流式**发文件（``f.name`` 是归一后的绝对路径）。

        头部与 :meth:`_put_body` 对齐（nosniff / CSP sandbox / SVG 转附件）；
        分块写出，避免导出产物（可能几百 MB）一次性读入内存。能取到长度就带
        ``Content-Length``，否则由关闭连接界定（HTTP/1.0）。
        """
        name = Path(getattr(f, "name", "") or download_name or "file").name
        ctype = (mimetypes.guess_type(name)[0]
                 or "application/octet-stream")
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
        if self._head_only:              # HEAD：只回头部
            return
        try:
            while True:
                chunk = f.read(1 << 16)
                if not chunk:
                    break
                self.wfile.write(chunk)
            self.wfile.flush()
        except _CLIENT_GONE:
            _log.debug("客户端断开文件传输 path=%s", self.path)

    def _serve_asset(self, asset,
                     download_name: Optional[str] = None) -> None:
        """``Asset`` → HTTP 响应；不暴露 path，用 ``Asset`` 的读取方法。"""
        data = asset.read_bytes()
        ctype = (mimetypes.guess_type(asset.name)[0]
                 or "application/octet-stream")
        # SVG 一律转附件（<img> 内联不受影响，直接导航变下载）
        name = download_name or (
            asset.name if _is_svg(asset.name, ctype) else None)
        self._put_body(200, data, ctype, download_name=name)

    def _safe_rel(self, rel: str) -> bool:
        return is_valid_rel_path(rel) and ".." not in rel

    def _fail_response(self, msg: str = "服务端内部错误",
                       code: int = 500) -> None:
        """兜底响应：响应头可能已发出，写失败也只记录不抛出。"""
        try:
            self._err(msg, code)
        except Exception as e:  # noqa: BLE001
            _log.debug("兜底响应发送失败（客户端可能已断开）: %s", e)

    def do_GET(self) -> None:  # noqa: N802
        # 异常不得穿出 BaseHTTPRequestHandler（否则空响应 + 断连）
        try:
            self._do_get()
        except _CLIENT_GONE as e:
            _log.debug("客户端断开 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001
            _log.exception("do_GET 异常 path=%s: %s", self.path, e)
            self._fail_response()

    def do_HEAD(self) -> None:  # noqa: N802
        """HEAD：**静态资源 / 首页**只回头部；其余路径 405（Allow: GET）。

        浏览器不发 HEAD（SPA 走 GET + ``?v=``），受益方是探测型客户端
        （``curl -I`` / 链接检查器 / 部分代理）—— 之前未实现，标准库默认 501。
        """
        path = unquote(urlparse(self.path).path)
        if not (path in ("/", "/index.html") or path.startswith("/static/")):
            self.send_response(405)
            self.send_header("Allow", "GET")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._head_only = True
        try:
            self.do_GET()                # 复用 GET 的路由与异常兜底
        finally:
            self._head_only = False

    def _do_get(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        # keep_blank_values：``?paths=`` 表示「根目录」这类显式空值
        # （各端点仍按 ``qs.get(k) or [""]`` 取值，行为与缺省一致）
        qs = parse_qs(parsed.query, keep_blank_values=True)
        lib = self.server.library
        tok = self._token()          # 调用者身份（cookie）；表里没有 → ""

        if path in ("/", "/index.html"):
            self._send(200, _index_page().encode("utf-8"),
                       "text/html; charset=utf-8")
            return
        if path.startswith("/static/"):
            self._send_static(path[len("/static/"):])
            return
        if path == "/api/tree":
            offset = _qint(qs, "offset", 0)    # 断线续传兜底
            limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
            root_resp = Session.current().uri_registry.resolve(
                "get://content/", token=tok)
            if not self._reply(root_resp, not_found="根目录不存在"):
                return
            c = root_resp.data
            meta = c.get("meta") or {}
            resp = Session.current().uri_registry.resolve(
                "library://content/?query=children&iter=1"
                f"&offset={offset}&limit={limit}",
                token=tok)
            if not self._reply(resp):
                return
            stream = resp.data
            if not isinstance(stream, ChildrenStream):
                return self._err("目录流不可用", 500)
            # 流式：首行 root + 全量条目数，随后逐条 TreeNode，末行 done
            self._stream_items(stream, head={
                "root": {
                    "kind": "dir",
                    "name": c.get("name", ""),
                    "path": c.get("path", ""),
                    "title": str(meta.get("title") or c.get("title")
                                 or "根目录"),
                    "description": str(meta.get("description") or ""),
                    "source": str(meta.get("source") or ""),
                },
                "total": stream.total,
            }, item_type=TreeNode)
            return
        if path == "/api/node":
            if "path" not in qs:               # 空值 = 根目录；缺参数 = 请求错误
                return self._err("缺少 path", 400)
            p = (qs.get("path") or [""])[0]
            offset = _qint(qs, "offset", 0)
            limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
            if p and not self._safe_rel(p):
                return self._err("路径不合法", 403)
            resp = Session.current().uri_registry.resolve(
                f"library://content/{p}?query=children&iter=1"
                f"&offset={offset}&limit={limit}", token=tok)
            if not self._reply(resp):
                return
            stream = resp.data
            if not isinstance(stream, ChildrenStream):
                return self._err("目录流不可用", 500)
            self._stream_items(stream, head={"total": stream.total},
                               item_type=TreeNode)
            return
        if path == "/api/search":
            q = (qs.get("q") or [""])[0]
            offset = _qint(qs, "offset", 0)
            limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
            resp = Session.current().uri_registry.resolve(
                "library://content/?query=search&iter=1"
                f"&q={quote(q, safe='')}&offset={offset}&limit={limit}",
                token=tok)
            if not self._reply(resp):
                return
            stream = resp.data
            if not isinstance(stream, SearchStream):
                return self._err("搜索流不可用", 500)
            self._stream_items(stream, head={"total": stream.total},
                               item_type=SearchHit)
            return
        if path == "/api/count":
            paths = qs.get("paths") or []
            counts: dict[str, int] = {}
            for p in paths:
                if p and not self._safe_rel(p):
                    continue
                resp = Session.current().uri_registry.resolve(
                    f"library://content/{p}?query=count", token=tok)
                if not resp.ok:
                    code, msg = _err_info(resp)
                    if _is_auth_error(code):
                        return self._err(msg, 401)
                    continue
                counts.update((resp.data or {}).get("counts") or {})
            self._json({"counts": counts})
            return

        # ---- 授权探测：前端 ensureAuth() 用它决定是否弹窗 ----
        # 判定交给 resolve（SecurityManager.check 是唯一鉴权点）。
        # 未授权 → resp.data["code"] == "unauthorized" → authed=False；
        # 其余（通过 / 资源不存在）→ authed=True。
        if path == "/api/auth/check":
            resp = Session.current().uri_registry.resolve(_AUTH_PROBE, token=tok)
            code, _ = _err_info(resp)
            authed = resp.ok or not _is_auth_error(code)
            self._json({"authed": authed})
            return

        # ---- 当前授权摘要（query @self）：未授权也是 200，供授权面板显示 ----
        if path == "/api/auth/info":
            resp = Session.current().uri_registry.resolve(
                "get://security/tokens/query/@self", token=tok)
            if not resp.ok:
                # 无 cookie / 未识别 / 已吊销 / 无 @self 授权 → 未授权（fail-closed）
                self._json({"authorized": False})
                return
            info = resp.data if isinstance(resp.data, dict) else {}
            renew = info.get("renew")
            if not isinstance(renew, dict):
                renew = {}
            self._json({
                "authorized": True,
                "kind": str(info.get("kind") or ""),
                "prefix": str(info.get("prefix") or ""),
                "permissions": [str(p)
                                for p in (info.get("permissions") or ())],
                "issued_at": info.get("issued_at"),
                "expires_at": info.get("expires_at"),
                # 续期状态（前端面板据此显示"可续期 / 单次最多 / 最长至"）
                "renew": {
                    "allowed": bool(renew.get("allowed")),
                    "max_duration": float(renew.get("max_duration") or 0.0),
                    "max_expires_at": float(renew.get("max_expires_at") or 0.0),
                },
            })
            return

        # ---- 权限覆盖判定（@self）：某组权限是否被当前 token 完整覆盖 ----
        # 前端用它给每个权限组打「✓ / ✗ / —」：鉴权仍全在 resolve 内
        # （``covers/@self`` 只判调用者自身）；未携带 token → covered=false。
        if path == "/api/auth/covers":
            perms = [p.strip()
                     for p in (qs.get("permissions") or [""])[0].split(",")
                     if p.strip()]
            if not perms:
                return self._err("缺少 permissions 参数", 400)
            resp = Session.current().uri_registry.resolve(
                "get://security/tokens/covers/@self?permissions="
                + quote(",".join(perms), safe=""), token=tok)
            if not resp.ok:
                code, msg = _err_info(resp)
                if code == ERROR_CODE_UNAUTHENTICATED:
                    return self._json({"covered": False})
                return self._err(msg or "覆盖判定不可用", _http_status(code))
            self._json({"covered": bool(resp.data)})
            return

        # ---- 可申请权限组（来自 config，纯元数据，不涉及资源） ----
        # 前端据此渲染勾选框（type: required / default / optional）；
        # 实际签发只认组名，通配符映射留在服务端。
        if path == "/api/auth/permissions":
            self._json({"groups": _auth_menu(),
                        "asking_code": {"length": _auth_code_len()}})
            return

        # ---- 内部资源：<img src> 走这里 ----
        if path == "/api/internal":
            uri = (qs.get("uri") or [""])[0]
            if not uri:
                return self._err("缺少 uri", 400)
            # origin 白名单（防 SSRF）：external 永不可从 HTTP 进来
            parsed = Parser.parse(uri)
            if parsed.origin_type not in ("assets", "content"):
                return self._err("不支持的 origin_type", 403)
            # runner 也要卡：`http(s)://assets/...` 的 origin_type 恰好是
            # assets，但 resolve_as_asset 对 http(s) 会短路到下载队列
            #（asset.py），完全绕过 registry / SecurityManager —— 未鉴权
            # 也能让后端发外部请求并回读结果。http(s) 一律拒。
            if parsed.runner in ("http", "https"):
                return self._err("不支持的 runner", 403)
            # 鉴权 + 分派全在 resolve 里（SecurityManager.check）。
            # 无 cookie / 无效 cookie → data["code"] == unauthorized → 401。
            resp, asset = lib.asset_store.resolve_as_asset(
                uri, tok, allow_download=True)
            if not resp.ok:
                code, msg = _err_info(resp)
                return self._err(msg or "资源不可用",
                                  _http_status(code))
            if asset is None or not asset.exists():
                return self._err("资源不可用", 404)
            return self._serve_asset(asset)

        if path == "/api/chapter":
            if "path" not in qs:               # 空值 = 根目录；缺参数 = 请求错误
                return self._err("缺少 path", 400)
            p = (qs.get("path") or [""])[0]
            # 空 path = 根目录（目录页需要），只拦「有内容但不合法」的路径
            if p and not self._safe_rel(p):
                return self._err("路径不合法", 403)
            # 章节定位就是 ``get://content/<rel>``：交给 resolve，
            # 鉴权 + 分派一起走。无 cookie / 无效 cookie → 401。
            # 占位符加载还在跑 → 先返回 loading，让前端轮询，不阻塞首屏
            st = Session.current().uri_registry.resolve(
                f"get://task/item/placeholder/{quote(p, safe='')}", token=tok)
            if st.ok and str(st.data.data.get("state") or "") == "running":
                self._json({"state": "loading", "path": p})
                return
            try:
                resp = Session.current().uri_registry.resolve(
                    f"get://content/{p}", token=tok)
            except Exception as e:
                _log.error("resolve(%s) 失败: %s", p, e, exc_info=True)
                return self._err(
                    f"章节加载失败: {type(e).__name__}: {e}", 500)
            if not resp.ok:
                code, msg = _err_info(resp)
                return self._err(msg or "章节不存在", _http_status(code))
            c = resp.data

            # 出参内容契约校验：章节响应为热路径，仅在 typecheck 模式
            # （trace / debug）开启，避免拖慢首屏。
            if typecheck_enabled() and isinstance(c, dict):
                check_out(c, Chapter, where="reply/chapter")

            # 整批预热：把本章节 HTML 里所有内部 URI 展开成 http URL 后入队。
            # expand / submit 幂等：已缓存 / 已入队 / 已完成自动跳过。
            uris = _collect_internal_uris(c.get("html", ""))
            if uris:
                try:
                    _warm_internal_uris(lib, tok, uris)
                except Exception as e:
                    _log.debug("chapter submit 失败: %s", e)

            nav = lib.nav(p)
            # Chapter 是 TypedDict（运行时无保证）：键可能缺失 / 形态不符，
            # 直接下标会把「缺字段」变成 500，一律按缺省值降级。
            meta = c.get("meta")
            meta = meta if isinstance(meta, dict) else {}
            chain = c.get("chain")
            chain = chain if isinstance(chain, list) else []
            self._json({
                "path": p,
                "title": str(c.get("title", "")),
                "name": str(c.get("name", "")),
                "author": str(meta.get("author", "")),
                "description": str(meta.get("description") or ""),
                "chain": [{"name": x.get("name", ""),
                           "title": x.get("title", "")}
                          for x in chain if isinstance(x, dict)],
                "html": c.get("html", ""),
                "index": nav["index"], "total": nav["total"],
                "prev": nav["prev"], "next": nav["next"],
                "is_dir": bool(c.get("is_dir")),
            })
            return

        if path == "/api/formats":
            resp = Session.current().uri_registry.resolve(
                "get://config/exports$formats", token=tok)
            if not self._reply(resp, not_found="导出格式不可用"):
                return
            self._json(_formats_view(resp.data, tok))
            return
        if path == "/api/task":
            kind = (qs.get("kind") or [""])[0]
            key = (qs.get("key") or [""])[0]
            if not kind or not key:
                return self._err("缺少 kind / key", 400)
            resp = Session.current().uri_registry.resolve(
                f"get://task/item/{kind}/{quote(key, safe='')}", token=tok)
            if not self._reply(resp, not_found="任务不存在"):
                return
            self._json(resp.data.data)
            return

        if path.startswith("/tasks/"):
            tail = path[len("/tasks/"):]
            kind, _, rest = tail.partition("/")
            tid, _, fname = rest.partition("/")
            # 产物名只允许**单段**：task/files 的键是 basename（safe_name 已把
            # 分隔符换成 `_`），多段路径不可能命中，明确拒绝并区分两类原因。
            if not is_valid_filename(kind) or not is_valid_filename(tid):
                return self._err("任务标识不合法", 403)
            if not fname or not is_valid_filename(fname):
                return self._err("产物名不合法（只能是单段文件名）", 403)
            resp = Session.current().uri_registry.resolve(
                f"get://task/item/{kind}/{tid}/{fname}", token=tok)
            if not self._reply(resp, not_found="文件不存在"):
                return
            with resp.data as f:
                self._serve_io(f, download_name=fname)
            return

        self._err("Not Found", 404)

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._do_post()
        except _CLIENT_GONE as e:
            _log.debug("客户端断开 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001
            _log.exception("do_POST 异常 path=%s: %s", self.path, e)
            self._fail_response()

    def _do_post(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/auth/request":
            return self._do_auth_request()
        if parsed.path == "/api/auth/renew":
            return self._do_auth_renew()
        if parsed.path == "/api/auth/revoke":
            return self._do_auth_revoke()
        if parsed.path != "/api/export":
            return self._err("Not Found", 404)

        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 4 * 1024 * 1024:
                return self._err("请求过大")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:
            return self._err(f"请求解析失败: {e}")

        # 入参边界校验（已知键宽容，未知键放行；失败只记录、不改流程）
        if not isinstance(payload, dict):
            # check_meta 只记录不抛错；非对象请求体必须在这里挡掉，
            # 否则下面的 payload.get(...) 会 AttributeError → 500。
            return self._err("请求体必须是 JSON 对象", 400)
        check_meta(payload, ExportRequest, where="api/export")
        for t in payload.get("targets") or []:
            if isinstance(t, dict):
                check_meta(t, ExportTarget, where="api/export/target")

        targets = payload.get("targets")
        if not isinstance(targets, list) or not targets:
            return self._err("请先勾选要导出的内容")

        clean: list = []
        for t in targets:
            if not isinstance(t, dict):
                continue
            p = str(t.get("path", "")).strip("/")
            k = "dir" if t.get("kind") == "dir" else "md"
            # 空 path = 根目录：只接受「整目录」（勾选根目录 = 导出整库）
            if p and not self._safe_rel(p):
                continue
            if not p and k != "dir":
                continue
            clean.append({"path": p, "kind": k})
        if not clean:
            return self._err("目标不合法")

        fmt = str(payload.get("format") or "")
        if not fmt:
            return self._err("未指定导出格式")

        options = {
            "font": payload.get("font"),
            "size_pt": payload.get("size_pt"),
            "line_height": payload.get("line_height"),
            "page_size": payload.get("page_size"),
            "margin_top_cm": payload.get("margin_top"),
            "margin_bottom_cm": payload.get("margin_bottom"),
            "margin_left_cm": payload.get("margin_left"),
            "margin_right_cm": payload.get("margin_right"),
            "encoding": payload.get("encoding"),
            "header": payload.get("header"),
            "page_numbers": payload.get("page_numbers"),
            "warm_images": payload.get("warm_images"),
        }

        # 创建导出任务本身就是一次 resolve：origin 创建任务并返回其 URI，
        # 鉴权同样只发生在 resolve 内部（未授权 → 401）。
        # 导出线程更长命：这里传的是**调用者 token**，由 origin 在必要处
        # 派生子 token 给后台任务使用（身份仍是「谁调用就用谁的」的延伸）。
        resp = Session.current().uri_registry.resolve(
            f"get://task/new/export/{fmt}", token=self._token(),
            targets=clean, options=options,
            name=str(payload.get("name") or ""),
            output=str(self.server.output_dir or ""))
        if not resp.ok:
            code, msg = _err_info(resp)
            return self._err(msg or "导出失败", _http_status(code, default=400))
        self._json({"task_id": str(resp.data).rsplit("/", 1)[-1]})

    def _read_json_body(self, *, limit: int = 256 * 1024) -> dict:
        """读 JSON 请求体；空 / 非法 → ``{}``（调用方按缺省处理）。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return {}
        if length <= 0 or length > limit:
            return {}
        try:
            obj = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            _log.debug("请求体解析失败: %s", e)
            return {}
        return obj if isinstance(obj, dict) else {}

    def _do_auth_request(self) -> None:
        """浏览器申请授权：前端勾选权限组 → 控制台 y/N → 通过则 Set-Cookie。

        权限组由 ``config.json`` 的 ``server.auth.groups`` 定义，前端只提交
        组名（``{"groups": [...]}``）；未知组名一律丢弃（客户端不能自造
        通配符），``required`` 组始终授予。控制台能看到前端勾了什么组。
        body 缺失（老客户端）→ 按 required + default 组处理。

        人工核对码：前端 ``{"code": "…", "client_id": "…"}`` —— 位数由
        ``server.auth.asking-code.length`` 决定（0 = 不使用核对码，退回
        y/N）：需要时码缺失 / 位数不符 → 400；终端要求手敲浏览器窗口显示的
        号码（``shown-in-console`` 控制是否在控制台打印）。``client_id`` 只作
        询问分组键（同 client 只弹一次、异 client 排队各自问一次），
        **不是授权因子**。

        询问走 ``_AUTH_GATE``：并发请求按客户端的决定复用；
        **每次申请各自派生 token**（不同权限组不混发）。

        cookie 用 HttpOnly + SameSite=Lax：防止 JS 侧 XSS 窃取，
        同时让跨站 POST 拿不到 Set-Cookie 响应（CSRF 保护）。
        有效期由 ``server.auth.token-max-ttl`` 决定（0 = 退回 cookie-days，
        两者皆 0 = 会话级）—— 与 token 的续期上限对齐，cookie 不会先失效。

        token 是**短有效期 + 可续期**：``server.auth.token-ttl`` 决定单次
        时长，签发时折算成 ``RenewPolicy`` 随 token 下发（单次时长 +
        绝对上限），页面自己续期（见 ``/api/auth/renew``）。
        """
        payload = self._read_json_body()
        # 入参边界校验（已知键宽容，未知键放行；失败只记录、不改流程）
        check_meta(payload, AuthRequest, where="api/auth/request")
        # 人工核对码：位数由配置决定；需要核对时缺失 / 位数不符 → 400（fail-closed）
        code_len = _auth_code_len()
        code = str(payload.get("code") or "")
        if code_len > 0:
            if not re.fullmatch(rf"\d{{{code_len}}}", code):
                return self._err(f"缺少有效的 {code_len} 位核对码", 400)
        else:
            code = ""            # 不使用核对码（退回 y/N 确认）
        client = str(payload.get("client_id") or "")
        if not _AUTH_CLIENT_RE.fullmatch(client):
            client = ""           # 形态非法 → 视作独立客户端（码才是比对凭证）
        raw = payload.get("groups")
        if raw is None:                # 老客户端：required + default
            ids: tuple[str, ...] = tuple(
                gid for gid, g in _auth_groups().items()
                if str(g.get("type") or "") in ("required", "default"))
        elif isinstance(raw, list):
            ids = tuple(str(x) for x in raw)
        else:
            return self._err("groups 必须是字符串列表", 400)

        picked, permissions = _resolve_permissions(ids)
        if not permissions:
            return self._err("未勾选任何有效权限组", 400)

        ttl = _auth_token_ttl()
        max_ttl = _auth_token_max_ttl()
        # 单次时长 > 0 才给续期策略：ttl = 0 表示"不过期"，此时续期没有意义
        renew = None
        if ttl > 0:
            renew = RenewPolicy(
                allowed=True, max_duration=float(ttl),
                max_expires_at=(time.time() + max_ttl if max_ttl > 0 else 0.0))
        token = _AUTH_GATE.decide(
            permissions, _permission_lines(picked, ttl, max_ttl),
            code=code, client_id=client, ttl=(float(ttl) or None),
            renew=renew, code_len=code_len, shown=_auth_code_shown())
        if not token:
            return self._err("用户拒绝授权", 403)

        body = json.dumps({"ok": True, "groups": list(picked)},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie",
                         _set_cookie_header(str(token), _auth_cookie_max_age()))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


    def _do_auth_renew(self) -> None:
        """续期当前浏览器 token（``renew/@self``）：成功回新的过期时间。

        不可续期（未授予续期策略 / 已过期 / 已达 ``token-max-ttl`` 上限）
        → 401/403。前端静默忽略失败：真过期时数据请求会 401，由既有的
        ``ensureAuth()`` 流程接管重新申请。
        """
        resp = Session.current().uri_registry.resolve(
            "get://security/tokens/renew/@self", token=self._token())
        if not resp.ok:
            code, msg = _err_info(resp)
            return self._err(msg or "续期失败",
                             _http_status(code, default=403))
        data = resp.data if isinstance(resp.data, dict) else {}
        body = json.dumps({"ok": True, "expires_at": data.get("expires_at")},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _do_auth_revoke(self) -> None:
        """撤销当前浏览器 token（``revoke/@self``）：成功后清 cookie。

        目标锁定调用者自身（``@self``），需要 ``get://security/tokens/*/@self``
        授权（内置 ``manage`` 组，required）。撤销成功即 ``Set-Cookie`` 置空
        （``Max-Age=0``）；前端随后强制刷新界面。
        """
        resp = Session.current().uri_registry.resolve(
            "get://security/tokens/revoke/@self", token=self._token())
        if not resp.ok:
            code, msg = _err_info(resp)
            return self._err(msg or "撤销失败", _http_status(code))
        body = json.dumps({"ok": True, "revoked": bool(resp.data)},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        # 置空 + Max-Age=0 = 删除该 cookie
        self.send_header("Set-Cookie", _set_cookie_header("", 0))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def _open_url(url: str) -> None:
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def serve(library: Library, tasks_dir: str | Path, host: str = "127.0.0.1",
          port: int = 8000, open_browser: bool = False,
          output_dir: Optional[str | Path] = None) -> None:
    """阻塞运行 Web 服务器。Ctrl+C 停止。

    运行环境（目录 / 配置 / ROOT token）全部经 ``AppContext`` 读取。
    ``output_dir`` 非空时，每个完成的导出任务会额外复制一份到该目录。
    """
    tasks_dir = Path(tasks_dir)
    tasks_dir.mkdir(parents=True, exist_ok=True)
    manager = Session.current().tasks
    manager.cleanup(force_sweep=True)
    manager.start_sweeper()
    server = ExportServer((host, port), library, tasks_dir,
                          Path(output_dir) if output_dir else None)
    url = server.url
    from ..core.console import console
    console.print(f"\n  [green]本地阅读器已启动[/green]: {url}"
                  f"  [dim]（Ctrl+C 停止）[/dim]\n")
    if open_browser:
        import threading as _th
        _th.Timer(0.8, lambda: _open_url(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        from ..core.console import console as _c
        _c.print("\n[dim]已停止。[/dim]")
    finally:
        server.server_close()
