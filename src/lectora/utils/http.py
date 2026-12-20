# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一 HTTP 客户端：curl_cffi（每线程 Session 复用连接）+ urllib 兜底。

设计要点：
    - curl_cffi 的顶层 ``requests.get()`` 每次创建新 Session，不复用连接；
      这里为**每个工作线程**维持一个 Session，跨请求复用 TCP/TLS。
    - TLS 栈级错误才降级到 urllib；其它错误直接抛给调用方。
    - Cloudflare **管理挑战**（403/503 + ``cf-mitigated: challenge``）是另一条
      降级线：浏览器能过、脚本过不去，换 urllib 后端重发并在本进程按 host
      记住 —— 否则整本抓取会每个请求白打一次 curl。
    - 站点相关的请求头由各模块的 ``params.headers`` 显式传入：核心不含任何
      域名与站点规则。
    - ``User-Agent`` 只在 urllib 后端注入：curl 后端的仿真指纹自带一套自洽的
      UA，覆盖成别的版本会让 Cloudflare 直接判成挑战。
"""
from __future__ import annotations

import atexit
import ipaddress
import os
import socket
import ssl
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any, Callable, IO, Iterator, Mapping, Optional, cast

from .console import get_logger

_log = get_logger("core.http")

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


# curl_cffi 在 Windows 上默认读 certifi，urllib 读系统证书库；本机代理重签 TLS
# 时两者信任集不同，curl 报 (60) 而 urllib 正常。合并两者后交给 curl，保持
# 两个后端同一信任口径，不放宽校验。
# curl_cffi 自身只认 CURL_CA_BUNDLE / REQUESTS_CA_BUNDLE；SSL_CERT_FILE 是 urllib
# 的约定，留给 curl 会被忽略，需显式把该路径当作 verify 传给它。
_CURL_CA_ENV_VARS = ("CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE")
_CA_ENV_VARS = ("SSL_CERT_FILE",) + _CURL_CA_ENV_VARS
_CA_BUNDLE_LOCK = threading.Lock()
_ca_bundle: Optional[str] = None
_ca_bundle_done = False


def _remove_ca_bundle(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _make_curl_ca_bundle() -> Optional[str]:
    """决定 curl 的 verify：返回 CA 路径，或 None 交给 curl 默认。

    显式 CURL_CA_BUNDLE / REQUESTS_CA_BUNDLE 由 curl_cffi 自己读，返回 None；
    SSL_CERT_FILE 它不读，返回该路径由调用方显式传入。都未设时合并系统根与
    certifi，失败则 None。
    """
    if any(os.environ.get(v) and os.path.isfile(os.environ[v])
           for v in _CURL_CA_ENV_VARS):
        return None
    ssl_cert = os.environ.get("SSL_CERT_FILE")
    if ssl_cert and os.path.isfile(ssl_cert):
        return ssl_cert
    try:
        import certifi

        parts = [Path(certifi.where()).read_text(encoding="ascii")]
        parts.extend(ssl.DER_cert_to_PEM_cert(der)
                     for der in ssl.create_default_context().get_ca_certs(
                         binary_form=True))
        path = Path(tempfile.gettempdir()) / f"reader-curl-ca-{os.getpid()}.pem"
        path.write_text("\n".join(parts), encoding="ascii")
        atexit.register(_remove_ca_bundle, str(path))
        return str(path)
    except Exception:                        # noqa: BLE001 - CA 不可用退回默认
        _log.debug("无法生成 curl CA 包，使用默认配置", exc_info=True)
        return None


def _curl_ca_bundle() -> Optional[str]:
    global _ca_bundle, _ca_bundle_done
    if not _ca_bundle_done:
        with _CA_BUNDLE_LOCK:
            if not _ca_bundle_done:
                _ca_bundle = _make_curl_ca_bundle()
                _ca_bundle_done = True
    return _ca_bundle


#: Cloudflare 管理挑战的响应头（``403/503 + cf-mitigated: challenge``）。
_CF_MITIGATED = "cf-mitigated"
_CF_CHALLENGE = "challenge"


def _is_cf_challenge(resp: Any) -> bool:
    """是否是 Cloudflare 管理挑战（**不是**真的没权限）。

    这种 403 的语义是「先过 JS 校验」：浏览器能过、脚本过不去。
    """
    try:
        status = int(getattr(resp, "status_code", 0) or 0)
    except (TypeError, ValueError):
        return False
    if status not in (403, 503):
        return False
    hdrs = _headers_to_lower_dict(getattr(resp, "headers", {}))
    return _CF_CHALLENGE in hdrs.get(_CF_MITIGATED, "").lower()


def _is_cf_challenge_error(exc: BaseException) -> bool:
    """urllib 分支的 HTTPError 是否 Cloudflare 管理挑战。"""
    if not isinstance(exc, urllib.error.HTTPError):
        return False
    try:
        status = int(exc.code)
    except (TypeError, ValueError):
        return False
    if status not in (403, 503):
        return False
    hdrs = _headers_to_lower_dict(exc.headers or {})
    return _CF_CHALLENGE in hdrs.get(_CF_MITIGATED, "").lower()


def _host_of(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).netloc.lower()
    except ValueError:
        return ""


def _headers_to_lower_dict(
    headers: Mapping[str, object] | Message[str, str],
) -> dict[str, str]:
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





def _quiet_close(obj: Any) -> None:
    try:
        obj.close()
    except Exception:                       # noqa: BLE001 - 关闭失败不掩盖主错
        pass


# --------------------------------------------------------------------------- #
# 出站地址策略：禁自动重定向 + 逐跳校验
# --------------------------------------------------------------------------- #
#
# 服务端会拉取「内容里出现的 URL」（图片预热 / 下载队列），因此重定向不能盲目
# 跟随：302 足以把请求打到内网元数据端点（169.254.169.254）。这里统一为
# 「禁自动跟随 + 手动逐跳校验」，两个后端（curl / urllib）同口径。
#
# 策略边界：只拦**链路本地 / 保留 / 组播 / 未指定**的 IP 字面量与非 http(s)
# scheme。回环（127./::1）与 RFC1918 私网**放行** —— 本机 / LAN 图片源是合法
# 用法，且 `tests/test_core_http.py`、`tests/test_builtins_fetch.py` 都跑在
# 127.0.0.1 上。域名形态的私网解析（DNS rebinding）不在本检查范围。

_MAX_REDIRECTS = 3


def _is_allowed_url(url: str) -> bool:
    """目标是否允许出站：http(s)，且主机不是可疑 IP 字面量。"""
    try:
        parts = urllib.parse.urlsplit(url or "")
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").strip()
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True                      # 域名：交给网络层解析
    # 顺序有讲究：先明确拒绝，再明确放行，最后看保留段 ——
    # IPv6 的 ``is_reserved`` 覆盖 ``::/8``（**含** ::1），先判它会把回环一起拒掉。
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    if ip.is_loopback or ip.is_private:   # 本机 / LAN 源
        return True
    return not ip.is_reserved


def _require_allowed_url(url: str) -> None:
    if not _is_allowed_url(url):
        raise ValueError(f"拒绝访问该地址：{url!r}")


def _redirect_target(current: str, status: int,
                     location: str) -> Optional[str]:
    """``3xx + Location`` → 下一跳绝对 URL；否则 ``None``（当前响应即最终响应）。"""
    if not (300 <= int(status) < 400) or not location:
        return None
    return urllib.parse.urljoin(current, location.strip())


def _curl_fetch(session: Any, method: str, url: str, *, impersonate: str,
                timeout: float, headers: dict[str, str], stream: bool) -> Any:
    """curl 分支：**禁自动重定向**，手动逐跳跟随并校验目标地址。

    返回最终响应对象（体未读；调用方负责读取 / 关闭）。
    """
    cur = url
    for _ in range(_MAX_REDIRECTS + 1):
        _require_allowed_url(cur)
        if method == "HEAD":
            r = session.head(cur, impersonate=impersonate, timeout=timeout,
                             headers=headers, allow_redirects=False)
        else:
            r = session.get(cur, impersonate=impersonate, timeout=timeout,
                            headers=headers, stream=stream,
                            allow_redirects=False)
        nxt = _redirect_target(cur, int(r.status_code),
                               str(r.headers.get("Location") or ""))
        if nxt is None:
            return r
        _quiet_close(r)
        cur = nxt
    raise ValueError(f"重定向次数过多：{url!r}")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止 urllib 自动跟随重定向（改由 :func:`_urllib_open` 逐跳校验）。"""

    def redirect_request(  # noqa: N802
            self, req: urllib.request.Request, fp: IO[bytes], code: int,
            msg: str, headers: Message, newurl: str,
    ) -> Optional[urllib.request.Request]:
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def _urllib_open(url: str, *, timeout: float, headers: dict[str, str],
                 method: str = "GET") -> Any:
    """urllib 分支：与 curl 同口径的逐跳校验（禁自动跟随）。"""
    cur = url
    for _ in range(_MAX_REDIRECTS + 1):
        _require_allowed_url(cur)
        req = urllib.request.Request(cur, headers=headers, method=method)
        try:
            resp = _NO_REDIRECT_OPENER.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            nxt = _redirect_target(
                cur, int(e.code),
                str(e.headers.get("Location") or "") if e.headers else "")
            if nxt is None:
                raise
            _quiet_close(e)
            cur = nxt
            continue
        nxt = _redirect_target(cur, int(getattr(resp, "status", 0) or 0),
                               str(resp.headers.get("Location") or ""))
        if nxt is None:
            return resp
        _quiet_close(resp)
        cur = nxt
    raise ValueError(f"重定向次数过多：{url!r}")


def transport_errors() -> tuple[type[BaseException], ...]:
    """传输层「可重试」异常集合（urllib 与 curl 两套后端的并集）。

    供调用方组装 ``pipeline.executor.retry_call(..., retry_on=transport_errors())``：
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
        self._curl_disabled: bool = False
        #: 吃过 Cloudflare 挑战的 host（本进程）：直连 urllib，不再白打 curl。
        self._urllib_hosts: set[str] = set()
        self._lock: threading.Lock = threading.Lock()
        self._tls: threading.local = threading.local()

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
            # curl_cffi 标注 verify 为 bool，运行时接受 CA 包路径。
            s = crequests.Session(verify=cast(Any, _curl_ca_bundle()))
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

    def _disable_curl(self, reason: object = "") -> None:
        """关闭 curl 后端（TLS 栈级错误）；首次降级打一条日志。"""
        first = False
        with self._lock:
            if not self._curl_disabled:
                self._curl_disabled = True
                first = True
        self._clear_session()
        if first and reason:
            _log.warning("curl 后端不可用（%s），后续请求改用 urllib", reason)

    def reset_session(self) -> None:
        """清空当前线程的 session（重试前调用，避免残留 cookie/连接）。"""
        self._clear_session()

    # ---- 请求头组装 ---- #

    def _build_headers(self, url: str,
                       extra: Optional[dict[str, str]]) -> dict[str, str]:
        h: dict[str, str] = {"User-Agent": _BROWSER_UA}
        if extra:
            h.update(extra)
        return h

    def _curl_headers(self, url: str,
                      extra: Optional[dict[str, str]]) -> dict[str, str]:
        """curl 后端的请求头：**不**注入固定 UA（除非调用方显式给了）。

        ``impersonate`` 已经把 UA / TLS / HTTP2 指纹调成同一版本；再用
        ``_BROWSER_UA`` 覆盖成别的版本，Cloudflare 会直接判成挑战
        （实测同一 hosts 覆盖 UA 必 403、不覆盖必 200）。
        """
        h = self._build_headers(url, extra)
        if not any(k.lower() == "user-agent" for k in (extra or {})):
            h.pop("User-Agent", None)
        return h

    # ---- Cloudflare 挑战：按 host 记忆 urllib 后端 ---- #

    def _urllib_only(self, url: str) -> bool:
        return _host_of(url) in self._urllib_hosts

    def _mark_challenge(self, url: str) -> None:
        host = _host_of(url)
        if host:
            self._urllib_hosts.add(host)
        _log.debug("Cloudflare 挑战（%s）：改用 urllib 后端并记住该 host", host)

    def _unmark_challenge(self, url: str) -> None:
        """urllib 也吃到挑战时撤销记忆：下次重新尝试 curl 后端。

        挑战是概率性的（同一 host 交替 403/200），永久锁 urllib 反而堵死恢复
        路径。清 session 同时丢掉累积的 ``__cf_bm`` cookie，避免它把下一次
        curl 请求继续判成挑战。
        """
        host = _host_of(url)
        if host:
            self._urllib_hosts.discard(host)
        self._clear_session()
        _log.debug("Cloudflare 挑战（%s）：urllib 也被拦，撤销记忆并重置 curl", host)

    # ---- 基础请求 ---- #

    def get_bytes(self, url: str, timeout: int = 30,
                  headers: Optional[dict[str, str]] = None,
                  impersonate: str = "chrome") -> bytes:
        h = self._build_headers(url, headers)

        # 挑战是概率性的：curl 吃到挑战转 urllib；urllib 也吃到就撤销记忆、
        # 重置 session 再走一轮 curl。最多两轮，避免无限循环。
        for _round in range(2):
            session = self._get_session()
            if session is not None and not self._urllib_only(url):
                try:
                    r = _curl_fetch(session, "GET", url, impersonate=impersonate,
                                    timeout=timeout, stream=False,
                                    headers=self._curl_headers(url, headers))
                    if not _is_cf_challenge(r):
                        r.raise_for_status()
                        return r.content or b""
                    _quiet_close(r)
                    self._mark_challenge(url)
                except Exception as e:
                    if _is_tls_stack_error(e):
                        self._disable_curl(e)
                    else:
                        raise

            try:
                with _urllib_open(url, timeout=timeout, headers=h) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                if _round == 0 and _is_cf_challenge_error(e):
                    self._unmark_challenge(url)
                    continue
                raise
        raise RuntimeError("CF 挑战重试耗尽")  # pragma: no cover

    def get_text(self, url: str, timeout: int = 30,
                 headers: Optional[dict[str, str]] = None) -> str:
        return self.get_bytes(url, timeout, headers).decode("utf-8", errors="replace")

    # ---- 流式请求 ---- #

    def open_stream(self, url: str, timeout: float = 30,
                    headers: Optional[dict[str, str]] = None,
                    impersonate: str = "chrome") -> StreamResponse:
        """流式 GET（**流式下载的唯一入口**；复用本线程 Session）。

        - ``timeout`` 是**每次读 / 低速**语义：慢但持续的下载不会被掐断，
          只在长时间无数据时失败（curl 侧映射为低速窗口）
        - 与 :meth:`get_bytes` 同一套请求头（UA + 按 host 自动头）
        - TLS 栈级错误 → 关掉 curl，改用 urllib 分支
        - 调用方负责消费与关闭：``with ... as resp: for b in resp.chunks():``
        """
        h = self._build_headers(url, headers)

        for _round in range(2):
            session = self._get_session()
            if session is not None and not self._urllib_only(url):
                try:
                    r = _curl_fetch(session, "GET", url, impersonate=impersonate,
                                    timeout=timeout, stream=True,
                                    headers=self._curl_headers(url, headers))
                    if not _is_cf_challenge(r):
                        r.raise_for_status()
                        return StreamResponse(
                            int(r.status_code), _headers_to_lower_dict(r.headers),
                            # 不给 chunk_size：curl 会忽略它并告警，按到达粒度产出即可
                            lambda _size: r.iter_content(),
                            lambda: _quiet_close(r))
                    _quiet_close(r)
                    self._mark_challenge(url)
                except Exception as e:
                    if _is_tls_stack_error(e):
                        self._disable_curl(e)
                    else:
                        raise

            try:
                resp = _urllib_open(url, timeout=timeout, headers=h)
                break
            except urllib.error.HTTPError as e:
                if _round == 0 and _is_cf_challenge_error(e):
                    self._unmark_challenge(url)
                    continue
                raise
        else:  # pragma: no cover
            raise RuntimeError("CF 挑战重试耗尽")

        read = getattr(resp, "read1", None) or resp.read

        def _iter(size: int) -> Iterator[bytes]:
            """逐块读取（``chunks()`` 的契约是**迭代器**，不是单次读取结果）。"""
            while True:
                chunk = read(size)
                if not chunk:
                    return
                yield chunk

        return StreamResponse(int(getattr(resp, "status", 0) or 0),
                              _headers_to_lower_dict(resp.headers),
                              _iter, lambda: _quiet_close(resp))

    # ---- 响应头探测 ---- #

    def head(self, url: str, timeout: int = 30,
             headers: Optional[dict[str, str]] = None) -> dict[str, str]:
        h = self._build_headers(url, headers)

        session = self._get_session()
        if session is not None and not self._urllib_only(url):
            try:
                r = _curl_fetch(session, "HEAD", url, impersonate="chrome",
                                timeout=timeout, stream=False,
                                headers=self._curl_headers(url, headers))
                if not _is_cf_challenge(r):
                    r.raise_for_status()
                    return _headers_to_lower_dict(r.headers)
                _quiet_close(r)
                self._mark_challenge(url)
            except Exception as e:
                if _is_tls_stack_error(e):
                    self._disable_curl(e)
                else:
                    raise

        with _urllib_open(url, timeout=timeout, headers=h,
                          method="HEAD") as resp:
            return _headers_to_lower_dict(resp.headers)

    def probe_range(self, url: str, timeout: int = 15,
                    headers: Optional[dict[str, str]] = None
                    ) -> tuple[int, bool]:
        h = self._build_headers(url, headers)
        h["Range"] = "bytes=0-0"

        session = self._get_session()
        if session is not None and not self._urllib_only(url):
            try:
                r = _curl_fetch(session, "GET", url, impersonate="chrome",
                                timeout=timeout, stream=True,
                                headers=self._curl_headers(url, headers))
                challenge = _is_cf_challenge(r)
                try:
                    code = int(r.status_code)
                    hdrs = _headers_to_lower_dict(r.headers)
                finally:
                    _quiet_close(r)
                if challenge:
                    self._mark_challenge(url)
                else:
                    if code == 206:
                        total = _parse_content_range_total(
                            hdrs.get("content-range", ""))
                        if total is not None:
                            return total, True
                    cl = hdrs.get("content-length", "")
                    if cl.isdigit():
                        return int(cl), False
                    return 0, False
            except Exception as e:
                if _is_tls_stack_error(e):
                    self._disable_curl(e)

        try:
            with _urllib_open(url, timeout=timeout, headers=h) as resp:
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