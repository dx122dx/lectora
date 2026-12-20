# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Web 浏览与导出服务器。

HTTP 层只用标准库。
"""
from __future__ import annotations

import json
import mimetypes
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import IO, Any, Callable, Optional
from urllib.parse import quote, unquote, urlparse

from lectora.components.content.component import LibraryComponent
from lectora.components.content.library import ChildrenStream, Library, SearchStream
from lectora.components.paths.component import PathsComponent
from lectora.components.task.component import TaskComponent
from lectora.utils.console import get_logger
from lectora.utils.paths import is_contained, is_valid_rel_path
from lectora.components.resource.asset import Asset
from lectora.components.security import TokenLike, TokenStr
from lectora.typecheck import FreeDict, check_out
from lectora.utils._typing import TypedDictType
from lectora.core.session import Session
from .http_util import (_CLIENT_GONE, _COOKIE_NAME, _as_dict, _is_svg,
                        _json_safe, _read_cookie)
from .routes import dispatch_get, dispatch_post
from .static_assets import _STATIC_DIR

_log = get_logger("webview")


class ExportServer(ThreadingHTTPServer):
    daemon_threads = True

    library: Library
    tasks_dir: Path
    output_dir: Optional[Path]
    parent_token: Optional[TokenLike]

    def __init__(self, addr: tuple[str, int], library: Library,
                 tasks_dir: Path,
                 output_dir: Optional[Path] = None, *,
                 parent_token: Optional[TokenLike] = None) -> None:
        self.library = library
        self.tasks_dir = tasks_dir
        self.output_dir = output_dir
        # 浏览器 token 的签发父身份：由 serve() 自上而下传入，请求链不查 Session。
        self.parent_token = parent_token
        super().__init__(addr, ExportHandler)

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


class ExportHandler(BaseHTTPRequestHandler):
    server: ExportServer  # pyright: ignore[reportIncompatibleVariableOverride]

    # 任务 id / 产物文件名 / rel 路径的合法性统一在 ``lectora.utils.paths``：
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
              ctype: str = "application/json; charset=utf-8",
              cache: str = "no-store") -> None:
        # JSON / HTML 文档走这里：加 nosniff，但不沙箱化（SPA 要跑自己的 JS）
        self._put_body(code, body, ctype, cache=cache, sandbox=False)

    def _send_static(self, rel: str) -> None:
        fp = (_STATIC_DIR / rel).resolve()
        if not fp.is_file() or not is_contained(fp, _STATIC_DIR):
            self._json({"error": "not found"}, code=404)
            return
        ctype = {
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".ico": "image/x-icon",
            ".woff": "font/woff",
            ".woff2": "font/woff2",
            ".ttf": "font/ttf",
            ".otf": "font/otf",
            ".map": "application/json; charset=utf-8",
        }.get(fp.suffix, mimetypes.guess_type(fp.name)[0] or "application/octet-stream")
        try:
            body = fp.read_bytes()
        except OSError as e:                       # 不裸抛
            _log.error("静态资源读取失败 %s: %s", fp, e)
            self._err("静态资源不可读", 404)
            return
        # Vite 产物位于 assets/ 且文件名带内容哈希，可长期不可变缓存。
        cache = "public, max-age=31536000, immutable" if rel.startswith("assets/") else "no-cache"
        self._put_body(200, body, ctype, cache=cache,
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

    def _stream_line(self, obj: Any, *, flush: bool = True) -> None:
        """写一行 NDJSON；``flush=False`` 交给批处理统一刷出。"""
        line = json.dumps(obj, ensure_ascii=False, default=str) + "\n"
        self.wfile.write(line.encode("utf-8"))
        if flush:
            self.wfile.flush()

    def _stream_end(self) -> None:
        """流收尾：置关闭标记（无 Content-Length，由关闭界定消息体）。"""
        self.wfile.flush()
        self.close_connection = True

    def _stream_items(self, stream: ChildrenStream | SearchStream, *,
                      head: Optional[FreeDict] = None,
                      item_type: Optional[TypedDictType] = None,
                      tail: Optional[Callable[[], FreeDict]] = None) -> None:
        """把惰性条目流写成 NDJSON：``head``（可选）→ 逐条 → ``tail`` → ``done``。

        - 鉴权已在 ``resolve`` 内完成，**通过后才走到这里**；
        - typecheck 模式逐条校验 ``item_type``（热路径免检，保护首屏）；
        - ``tail`` 在条目走后求值：给「首行还报不出总数」的流（搜索边扫边出）
          补一条收尾数据，它仍排在 ``done`` 之前；
        - 大列表按行数 / 时间批量 flush：逐条 flush 在 Windows 上会被系统调用
          拖慢到数秒；首条仍立刻刷出，保证流式可见；
        - 中途异常只能追加 ``{"error": …}`` 行（状态码已发出）；
        - 客户端断开按 ``_CLIENT_GONE`` 吞掉并记 DEBUG，不刷屏。
        """
        try:
            self._stream_start()
            if head is not None:
                self._stream_line(head)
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
                if item_type is not None:
                    check_out(item, item_type, where="stream/item")
                _emit(item)
            if tail is not None:
                _emit(tail())
            _emit({"done": True})
            if pending:
                self.wfile.flush()
            self._stream_end()
        except _CLIENT_GONE as e:
            _log.debug("客户端断开流式响应 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001（已写字节，只能报错误行）
            _log.exception("流式响应异常 path=%s: %s", self.path, e)
            try:
                self._stream_line({"error": "服务端内部错误"})
            except Exception:  # noqa: BLE001
                pass

    def _token(self) -> Optional[TokenLike]:
        """本次请求的**调用者身份** = cookie 里的 token（缺失 / 非法 → None）。

        handler **不构造环境**：Library / 目录由 core 层的 Session 提供，这里只
        把「谁在请求」交给 resolve，并负责**文本边界**：cookie 裸串经
        ``TokenStr.of`` 转成 token 类型（这是唯一的 str → token 入口）。
        鉴权仍是 ``UriRegistry.resolve`` 内部的 ``SecurityManager.check``
        —— 唯一鉴权点。
        """
        return TokenStr.of(_read_cookie(self, _COOKIE_NAME))

    def _serve_io(self, f: IO[bytes],
                  download_name: Optional[str] = None) -> None:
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

    def _serve_asset(self, asset: Asset,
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
            dispatch_get(self)
        except _CLIENT_GONE as e:
            _log.debug("客户端断开 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001
            _log.exception("do_GET 异常 path=%s: %s", self.path, e)
            self._fail_response()

    def do_HEAD(self) -> None:  # noqa: N802
        """HEAD：**静态资源 / 首页**只回头部；其余路径 405（Allow: GET）。

        浏览器不发 HEAD（SPA 走 GET + ``?v=``），受益方是探测型客户端
        （``curl -I`` / 链接检查器 / 部分代理）—— 标准库默认只回 501。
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


    def do_POST(self) -> None:  # noqa: N802
        try:
            dispatch_post(self)
        except _CLIENT_GONE as e:
            _log.debug("客户端断开 path=%s: %s", self.path, e)
        except Exception as e:  # noqa: BLE001
            _log.exception("do_POST 异常 path=%s: %s", self.path, e)
            self._fail_response()


    def _read_json_body(self, *, limit: int = 256 * 1024) -> FreeDict:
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
        return _as_dict(obj)






def _open_url(url: str) -> None:
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def serve(session: Session, token: TokenLike | None,
          host: str = "127.0.0.1", port: int = 8000,
          open_browser: bool = False,
          output_dir: Optional[str | Path] = None) -> None:
    """阻塞运行 Web 服务器。Ctrl+C 停止。

    环境（Library / 任务目录 / 任务管理器）取自 Session；``token`` 是入口授予
    的管理身份，用作浏览器 token 的签发父身份。``output_dir`` 非空时，每个完成
    的导出任务会额外复制一份到该目录。
    """
    tasks_dir = Path(session.get[PathsComponent]().tasks_dir)
    tasks_dir.mkdir(parents=True, exist_ok=True)
    manager = session.get[TaskComponent]()
    manager.cleanup(force_sweep=True)
    manager.start_sweeper()
    server = ExportServer((host, port), session.get[LibraryComponent](),
                          tasks_dir,
                          Path(output_dir) if output_dir else None,
                          parent_token=token)
    url = server.url
    from lectora.utils.console import console
    console.print(f"\n  [green]本地阅读器已启动[/green]: {url}"
                  f"  [dim]（Ctrl+C 停止）[/dim]\n")
    if open_browser:
        import threading as _th
        _th.Timer(0.8, lambda: _open_url(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        from lectora.utils.console import console as _c
        _c.print("\n[dim]已停止。[/dim]")
    finally:
        server.server_close()
