# -*- coding: utf-8 -*-
"""统一 HTTP 客户端：curl_cffi（每线程 Session 复用连接）+ urllib 兜底。

关键改进：
    - curl_cffi 的顶层 ``requests.get()`` 每次创建新 Session，不复用连接；
      这里为**每个工作线程**维持一个 Session，跨请求复用 TCP/TLS。
    - 只有 TLS 栈级错误才降级到 urllib；其它错误直接抛给调用方。
    - 按 host 自动附加请求头（如 Referer），避免每个模块各自实现。
"""
from __future__ import annotations

import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterator, Optional

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

_TLS_STACK_MARKERS = (
    "ssl certificate",
    "unable to get local issuer",
    "certificate verify failed",
    "self-signed certificate",
    "curl: (60)",
    "curl: (77)",
)


def _is_tls_stack_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(k in msg for k in _TLS_STACK_MARKERS)


def _headers_to_lower_dict(headers) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        items = headers.items()
    except AttributeError:
        return out
    for k, v in items:
        if v is None:
            continue
        out[str(k).lower()] = str(v)
    return out


def _parse_content_range_total(value: str) -> Optional[int]:
    if not value or "/" not in value:
        return None
    tail = value.rsplit("/", 1)[-1].strip()
    if not tail or tail == "*" or not tail.isdigit():
        return None
    return int(tail)


def _auto_headers(url: str) -> dict[str, str]:
    """按 host 自动附加请求头。已存在的键不会被覆盖。"""
    h: dict[str, str] = {}
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return h
    host = parsed.netloc.lower()

    if "huijiwiki.com" in host:
        scheme = parsed.scheme or "https"
        h["Referer"] = f"{scheme}://{host}/"
        h["Accept"] = ("text/html,application/xhtml+xml,"
                       "application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8")
        h["Accept-Language"] = "zh-CN,zh;q=0.9,en;q=0.5"
        h["Sec-Fetch-Dest"] = "document"
        h["Sec-Fetch-Mode"] = "navigate"
        h["Sec-Fetch-Site"] = "same-origin"
        h["Sec-Fetch-User"] = "?1"
        h["Upgrade-Insecure-Requests"] = "1"

    return h


def _quiet_close(obj: Any) -> None:
    try:
        obj.close()
    except Exception:                       # noqa: BLE001 - 关闭失败不掩盖主错
        pass


def transport_errors() -> tuple[type[BaseException], ...]:
    """传输层「可重试」异常集合（urllib 与 curl 两套后端的并集）。

    供调用方组装 ``core.retry.retry_call(..., retry_on=transport_errors())``：
    两个后端的异常类型不同（``socket.timeout`` / ``URLError`` vs curl 的
    ``RequestException``），但语义都是"这次传输失败，可重试"。
    """
    errs: tuple[type[BaseException], ...] = (
        socket.timeout, urllib.error.URLError, ConnectionError, OSError)
    try:
        from curl_cffi.requests.exceptions import RequestException
    except ImportError:                     # pragma: no cover - curl 缺失时
        return errs
    return errs + (RequestException,)


class StreamResponse:
    """流式响应：``status`` + ``headers``（小写键）+ ``chunks(size)``。

    必须关闭（``with ctx.http.open_stream(url) as resp:``）；``chunks()``
    只能迭代一次（后端的迭代器不可重放）。
    """

    __slots__ = ("status", "headers", "_closer", "_make", "_used")

    def __init__(self, status: int, headers: dict[str, str],
                 make_iter: Callable[[int], Iterator[bytes]],
                 closer: Callable[[], None]) -> None:
        self.status = status
        self.headers = headers
        self._make = make_iter
        self._closer = closer
        self._used = False

    def header(self, name: str, default: str = "") -> str:
        """响应头（大小写不敏感）。"""
        return self.headers.get(name.lower(), default)

    def chunks(self, size: int = 64 * 1024) -> Iterator[bytes]:
        """逐块读响应体。

        ``size`` 只是**建议值**：urllib 后端用 ``read1(size)`` 生效；curl
        后端按 libcurl 的到达粒度产出（无法指定，也不影响进度上报频率）。
        """
        if self._used:
            raise RuntimeError("StreamResponse.chunks() 只能迭代一次")
        self._used = True
        return self._make(size)

    def close(self) -> None:
        self._closer()

    def __enter__(self) -> "StreamResponse":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class HttpHelper:
    """统一 HTTP 客户端。

    连接复用策略：
        - 每个线程持有独立的 curl_cffi Session，跨请求复用 TCP/TLS；
        - 线程退出时 Session 随 threading.local 一起被 GC。
    """

    def __init__(self) -> None:
        self._curl_disabled = False
        self._lock = threading.Lock()
        self._tls = threading.local()

    # ---- 内部：Session 管理 ---- #

    def _get_session(self) -> Optional[Any]:
        if self._curl_disabled:
            return None
        try:
            from curl_cffi import requests as crequests  # type: ignore
        except ImportError:
            with self._lock:
                self._curl_disabled = True
            return None

        s = getattr(self._tls, "session", None)
        if s is None:
            s = crequests.Session()
            self._tls.session = s
        return s

    def _clear_session(self) -> None:
        s = getattr(self._tls, "session", None)
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
            try:
                del self._tls.session
            except AttributeError:
                pass

    def _disable_curl(self) -> None:
        with self._lock:
            self._curl_disabled = True
        self._clear_session()

    def reset_session(self) -> None:
        """清空当前线程的 session（重试前调用，避免残留 cookie/连接）。"""
        self._clear_session()

    # ---- 请求头组装 ---- #

    def _build_headers(self, url: str,
                       extra: Optional[dict[str, str]]) -> dict[str, str]:
        h: dict[str, str] = {"User-Agent": _BROWSER_UA}
        h.update(_auto_headers(url))
        if extra:
            h.update(extra)
        return h

    # ---- 基础请求 ---- #

    def get_bytes(self, url: str, timeout: int = 30,
                  headers: Optional[dict[str, str]] = None,
                  impersonate: str = "chrome") -> bytes:
        h = self._build_headers(url, headers)

        session = self._get_session()
        if session is not None:
            try:
                r = session.get(url, impersonate=impersonate,
                                timeout=timeout, headers=h)
                r.raise_for_status()
                return r.content or b""
            except Exception as e:
                if _is_tls_stack_error(e):
                    self._disable_curl()
                else:
                    raise

        req = urllib.request.Request(url, headers=h)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()

    def get_text(self, url: str, timeout: int = 30,
                 headers: Optional[dict[str, str]] = None) -> str:
        return self.get_bytes(url, timeout, headers).decode("utf-8", errors="replace")

    # ---- 流式请求 ---- #

    def open_stream(self, url: str, timeout: float = 30,
                    headers: Optional[dict[str, str]] = None,
                    impersonate: str = "chrome") -> StreamResponse:
        """流式 GET（**流式下载的唯一入口**；复用本线程 Session）。

        - ``timeout`` 是**每次读 / 低速**语义：慢但持续的下载不会被掐断，
          只在长时间无数据时失败（curl 侧映射为低速窗口；实测见
          ``docs/src_reinvention_audit.md`` §8）
        - 与 :meth:`get_bytes` 同一套请求头（UA + 按 host 自动头）
        - TLS 栈级错误 → 关掉 curl，改用 urllib 分支
        - 调用方负责消费与关闭：``with ... as resp: for b in resp.chunks():``
        """
        h = self._build_headers(url, headers)

        session = self._get_session()
        if session is not None:
            try:
                r = session.get(url, impersonate=impersonate, timeout=timeout,
                                headers=h, stream=True)
                r.raise_for_status()
                return StreamResponse(
                    int(r.status_code), _headers_to_lower_dict(r.headers),
                    # 不给 chunk_size：curl 会忽略它并告警，按到达粒度产出即可
                    lambda _size: r.iter_content(),
                    lambda: _quiet_close(r))
            except Exception as e:
                if _is_tls_stack_error(e):
                    self._disable_curl()
                else:
                    raise

        req = urllib.request.Request(url, headers=h)
        resp = urllib.request.urlopen(req, timeout=timeout)
        reader = getattr(resp, "read1", None) or resp.read
        return StreamResponse(int(getattr(resp, "status", 0) or 0),
                              _headers_to_lower_dict(resp.headers),
                              reader, lambda: _quiet_close(resp))

    # ---- 响应头探测 ---- #

    def head(self, url: str, timeout: int = 30,
             headers: Optional[dict[str, str]] = None) -> dict[str, str]:
        h = self._build_headers(url, headers)

        session = self._get_session()
        if session is not None:
            try:
                r = session.head(url, impersonate="chrome",
                                 timeout=timeout, headers=h)
                r.raise_for_status()
                return _headers_to_lower_dict(r.headers)
            except Exception as e:
                if _is_tls_stack_error(e):
                    self._disable_curl()
                else:
                    raise

        req = urllib.request.Request(url, headers=h, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return _headers_to_lower_dict(resp.headers)

    def probe_range(self, url: str, timeout: int = 15,
                    headers: Optional[dict[str, str]] = None
                    ) -> tuple:
        h = self._build_headers(url, headers)
        h["Range"] = "bytes=0-0"

        session = self._get_session()
        if session is not None:
            try:
                r = session.get(url, impersonate="chrome", timeout=timeout,
                                headers=h, stream=True)
                try:
                    code = int(r.status_code)
                    hdrs = _headers_to_lower_dict(r.headers)
                finally:
                    try:
                        r.close()
                    except Exception:
                        pass
                if code == 206:
                    total = _parse_content_range_total(hdrs.get("content-range", ""))
                    if total is not None:
                        return total, True
                cl = hdrs.get("content-length", "")
                if cl.isdigit():
                    return int(cl), False
                return 0, False
            except Exception as e:
                if _is_tls_stack_error(e):
                    self._disable_curl()

        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                code = int(getattr(resp, "status", 0) or 0)
                hdrs = _headers_to_lower_dict(resp.headers)
            if code == 206:
                total = _parse_content_range_total(hdrs.get("content-range", ""))
                if total is not None:
                    return total, True
            cl = hdrs.get("content-length", "")
            if cl.isdigit():
                return int(cl), False
        except Exception:
            pass
        return 0, False


_default = HttpHelper()


def default_http() -> HttpHelper:
    return _default