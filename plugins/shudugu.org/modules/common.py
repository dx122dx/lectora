# -*- coding: utf-8 -*-
"""速读谷（www.suduguu.com）插件：请求层 + 站点域名候选。

**为什么不用 core 的 ``HttpHelper``**：它基于 curl_cffi，其 ``timeout`` 是
**总时长**；本站 TXT 端点服务端限速（实测 25~35 KB/s），单个分包 10MB+ 要下
好几分钟，必然超时。这里自带 urllib 流式下载 —— urllib 的 ``timeout`` 是
**每次读**的超时，天然适配慢速流。

站点域名多次迁移（sudugu.net → shudugu.org → suduguu.com）：页面类路径的
301 保留路径（urllib 自动跟随可用），但 **TXT 直链的 301 会丢查询参数**。
:class:`SiteResolver` 因此按「配置 > 缓存 > 默认」的候选域名探测，并采用
重定向终点域名；发现过的域名落进 plugin assets 的网址缓存。

同时，站点相关的请求头 / 节流默认值一律留在插件内，不改动 ``src/``。
"""
from __future__ import annotations

import contextlib
import html as _html
import json
import random
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Generator, Optional
from urllib.parse import urlsplit

BASE_URL = "https://www.suduguu.com"

#: 本插件的命名空间：plugin / module assets 区的目录名（自报家门）。
PLUGIN_NS = "shudugu.org"

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)
_ACCEPT = ("text/html,application/xhtml+xml,application/xml;q=0.9,"
           "image/avif,image/webp,*/*;q=0.8")

# 同一站点两次请求的最小间隔（秒）+ 随机抖动上界（秒）。
# 默认值偏保守：宁愿慢，也不要触发风控。
DEFAULT_MIN_INTERVAL = 2.0
DEFAULT_JITTER = 0.6
# 单次读超时（秒）。不是总时长 —— 慢速下载靠它判断连接是否已死。
DEFAULT_READ_TIMEOUT = 30.0

_CHUNK = 32 * 1024
_TICK_SEC = 0.05            # 进度上报最小间隔（秒）
_MAX_RETRY_AFTER = 300.0    # Retry-After 的可接受上界（秒）

# 重试没有意义、继续请求只会加剧风控的状态码 → 立即放弃
_FATAL_STATUS = frozenset({400, 401, 403, 404, 410, 451})
# 明确的风控 / 过载状态码 → 退避（并尊重 Retry-After）
_BACKOFF_STATUS = frozenset({429, 503})

_TAG_RE = re.compile(r"<[^>]+>")
_SPACES_RE = re.compile(r"[ \t\u3000\u00a0]+")
_EDGE_RE = re.compile(r"^[ \t\u3000\u00a0]+|[ \t\u3000\u00a0]+$")


class FetchError(RuntimeError):
    """一次请求最终失败（已耗尽重试）。"""


# --------------------------------------------------------------------------- #
# 节流
# --------------------------------------------------------------------------- #

_last_at: dict[str, float] = {}
_throttle_lock = threading.Lock()


def reset_throttle() -> None:
    """清空节流记录（供测试使用）。"""
    with _throttle_lock:
        _last_at.clear()


def throttle(url: str, min_interval: float = DEFAULT_MIN_INTERVAL,
             jitter: float = DEFAULT_JITTER) -> None:
    """按 host 串行节流：距上次请求不足 ``min_interval`` 就 sleep。

    额外的 ``[0, jitter]`` 随机抖动让节奏不像机器；下一次的**时间槽**在锁内
    先预约好，避免并发绕过（本插件的模块都是串行的，这里只是不留下隐患）。
    """
    host = _host(url)
    interval = max(0.0, float(min_interval or 0.0))
    extra = random.uniform(0.0, max(0.0, float(jitter or 0.0)))
    with _throttle_lock:
        now = time.monotonic()
        wait = max(0.0, interval - (now - _last_at.get(host, 0.0))) + extra
        # 预约下一次可用时间槽（含抖动），而不是只记本次发起时刻
        _last_at[host] = now + wait
    if wait > 0:
        time.sleep(wait)


def _host(url: str) -> str:
    try:
        from urllib.parse import urlsplit
        return urlsplit(url).netloc.lower() or url
    except ValueError:
        return url


# --------------------------------------------------------------------------- #
# 请求
# --------------------------------------------------------------------------- #

def request_headers(url: str, referer: Optional[str] = None,
                    extra: Optional[dict[str, str]] = None
                    ) -> dict[str, str]:
    """像浏览器访问那样自带 Accept / UA / Referer。"""
    h = {
        "User-Agent": _USER_AGENT,
        "Accept": _ACCEPT,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
    }
    if referer:
        h["Referer"] = referer
    if extra:
        h.update(extra)
    return h


@contextlib.contextmanager
def _open_response(url: str, *, referer: Optional[str],
                   extra_headers: Optional[dict[str, str]],
                   read_timeout: float) -> Generator[Any, None, None]:
    req = urllib.request.Request(
        url, headers=request_headers(url, referer, extra_headers))
    try:
        with urllib.request.urlopen(
                req, timeout=max(1.0, float(read_timeout))) as resp:
            yield resp
    except urllib.error.HTTPError as e:
        if e.code in _FATAL_STATUS:
            raise FetchError(
                f"HTTP {e.code} {url}（致命状态码，已放弃）") from e
        raise
    except socket.timeout as e:
        raise socket.timeout(f"读取超时（{read_timeout}s）{url}") from e


def _backoff(attempt: int, policy, exc: Optional[BaseException]) -> float:
    """第 ``attempt`` 次重试前的等待；429/503 尊重 ``Retry-After``。"""
    delay = max(0.0, float(policy.delay_for(attempt)))
    if isinstance(exc, urllib.error.HTTPError) and exc.code in _BACKOFF_STATUS:
        raw = ""
        try:
            raw = str(exc.headers.get("Retry-After") or "")
        except AttributeError:
            raw = ""
        try:
            want = float(raw.strip())
        except (TypeError, ValueError):
            want = 0.0
        if want > 0:
            delay = max(delay, min(want, _MAX_RETRY_AFTER))
        else:
            delay *= 2
    return delay


def fetch_page(url: str, *, policy, referer: Optional[str] = None,
               extra_headers: Optional[dict[str, str]] = None,
               min_interval: float = DEFAULT_MIN_INTERVAL,
               jitter: float = DEFAULT_JITTER,
               read_timeout: float = DEFAULT_READ_TIMEOUT
               ) -> tuple[bytes, str]:
    """取回整页字节 + **重定向终点 URL**（urllib 自动跟随后 ``geturl()``）。

    页面类路径的 301 通常保留路径 —— 终点 URL 就是新域名；调用方据此把
    后续请求切到新域名（见 :class:`SiteResolver`）。失败抛
    :class:`FetchError`。
    """
    attempts = policy.max_attempts()
    last: Optional[BaseException] = None
    for i in range(1, attempts + 1):
        throttle(url, min_interval, jitter)
        try:
            with _open_response(
                    url, referer=referer, extra_headers=extra_headers,
                    read_timeout=read_timeout) as resp:
                return resp.read(), str(resp.geturl() or url)
        except FetchError:
            raise
        except KeyboardInterrupt:
            raise
        except Exception as e:                       # noqa: BLE001（重试）
            last = e
            if i < attempts:
                time.sleep(_backoff(i, policy, e))
    raise FetchError(f"抓取失败（{attempts} 次尝试）{url}：{last}")


def fetch_bytes(url: str, *, policy, referer: Optional[str] = None,
                extra_headers: Optional[dict[str, str]] = None,
                min_interval: float = DEFAULT_MIN_INTERVAL,
                jitter: float = DEFAULT_JITTER,
                read_timeout: float = DEFAULT_READ_TIMEOUT) -> bytes:
    """取回整页字节（页面 < 1MB 用这个）。失败抛 :class:`FetchError`。"""
    return fetch_page(
        url, policy=policy, referer=referer, extra_headers=extra_headers,
        min_interval=min_interval, jitter=jitter,
        read_timeout=read_timeout)[0]


@contextlib.contextmanager
def _open_dest(dest: Any) -> Generator[Any, None, None]:
    """打开下载目标：``Path`` → 自己开关（截断重开）；可写流 → 清空后交出。

    可写流（如 ``open://assets/...?mode=wb`` 得到的 URI 句柄）**不关闭** ——
    谁打开谁关闭；重试时先 ``seek(0) + truncate(0)``，避免半截内容被追加。
    """
    if hasattr(dest, "write"):
        try:
            dest.seek(0)
            dest.truncate(0)
        except (OSError, ValueError):
            pass
        yield dest
        return
    with open(dest, "wb") as fh:
        yield fh


def stream_to_file(url: str, dest: Any, *, policy,
                   referer: Optional[str] = None,
                   extra_headers: Optional[dict[str, str]] = None,
                   min_interval: float = DEFAULT_MIN_INTERVAL,
                   jitter: float = DEFAULT_JITTER,
                   read_timeout: float = DEFAULT_READ_TIMEOUT,
                   on_bytes: Optional[Callable[[int], None]] = None
                   ) -> int:
    """边下边写到 ``dest``，返回字节数。

    ``dest`` 可以是本地 ``Path``，也可以是**已打开的可写二进制流**（例如
    ``ctx.uri.send("open", "assets/...", mode="wb")`` 得到的句柄）—— 后者
    让缓存直接落进 assets，全程不碰本地中转文件。

    关键点：``read_timeout`` 是**每次读**的超时，所以对限速数分钟的大包也
    成立；``policy`` 耗尽仍失败 → :class:`FetchError`（调用方负责清半成品）。
    """
    attempts = policy.max_attempts()
    last: Optional[BaseException] = None
    for i in range(1, attempts + 1):
        throttle(url, min_interval, jitter)
        try:
            with _open_response(
                    url, referer=referer, extra_headers=extra_headers,
                    read_timeout=read_timeout) as resp, \
                    _open_dest(dest) as fh:
                got = 0
                while True:
                    chunk = resp.read(_CHUNK)
                    if not chunk:
                        break
                    fh.write(chunk)
                    got += len(chunk)
                    if on_bytes is not None:
                        on_bytes(got)
                return got
        except FetchError:
            raise
        except KeyboardInterrupt:
            raise
        except Exception as e:                       # noqa: BLE001（重试）
            last = e
            if i < attempts:
                time.sleep(_backoff(i, policy, e))
    raise FetchError(f"下载失败（{attempts} 次尝试）{url}：{last}")


# --------------------------------------------------------------------------- #
# 站点候选（域名自愈）
# --------------------------------------------------------------------------- #

_URLS_MAX = 8

#: 网址缓存的 assets 语义路径（``ctx.uri.send`` 收 runner + 路径，不带 scheme）
_URLS_PATH = f"assets/plugins/{PLUGIN_NS}/urls.json"
_URLS_KEY = "urls"


def _origin_of(url: str) -> str:
    """``https://h/p?q`` → ``https://h``；非 http(s) / 缺 host → 空串。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


def load_known_urls(ctx: Any) -> list[str]:
    """读 plugin assets 的网址缓存（``{"urls": [...]}``）。

    缺失 / 损坏 / 非列表 → ``[]``（缓存不是功能必需，读失败不致命）。
    """
    try:
        resp = ctx.uri.send("get", f"{_URLS_PATH}${_URLS_KEY}")
    except Exception:                            # noqa: BLE001（缓存读失败）
        return []
    if not resp.ok or not isinstance(resp.data, list):
        return []
    out: list[str] = []
    for u in resp.data:
        origin = _origin_of(str(u or ""))
        if origin and origin not in out:
            out.append(origin)
    return out[:_URLS_MAX]


def save_known_urls(ctx: Any, urls: list[str]) -> None:
    """写回网址缓存；失败只告警（缓存不是功能必需）。"""
    payload = json.dumps({"urls": urls}, ensure_ascii=False,
                         indent=2).encode("utf-8")
    try:
        resp = ctx.uri.send("open", _URLS_PATH, mode="wb")
        if not resp.ok:
            info = resp.data if isinstance(resp.data, dict) else {}
            raise RuntimeError(str(info.get("message") or "open 失败"))
        with resp.data as fh:
            fh.write(payload)
    except Exception as e:                       # noqa: BLE001（写失败不中断）
        ctx.log(f"⚠ 网址缓存写入失败（忽略）：{e}")


class SiteResolver:
    """站点请求入口：按候选域名尝试，命中后收敛到重定向终点。

    候选顺序（去重保序）：当前生效域名 > 插件配置 ``base_url`` > 网址缓存 >
    :data:`BASE_URL`。首个请求即自然完成「探测」；某请求**致命失败**（如
    404）时换下一候选重试该请求 —— 全部失败才抛错（本站「书不存在」也是
    404，单候选失败不足以下结论）。

    命中后：采用终点 origin 作为生效域名（换域名时记日志），并把成功者
    写回网址缓存（置顶、去重、上限 :data:`_URLS_MAX`）。
    """

    def __init__(self, ctx: Any, *,
                 min_interval: float = DEFAULT_MIN_INTERVAL,
                 jitter: float = DEFAULT_JITTER,
                 read_timeout: float = DEFAULT_READ_TIMEOUT) -> None:
        self._ctx = ctx
        settings = getattr(ctx, "settings", None) or {}
        self._config = _origin_of(str(settings.get("base_url") or ""))
        self._urls = load_known_urls(ctx)
        self._base = ""
        self.min_interval = min_interval
        self.jitter = jitter
        self.read_timeout = read_timeout

    # ---- 只读视图 ---- #

    @property
    def base(self) -> str:
        """当前生效域名（尚未命中任何请求时为空串）。"""
        return self._base

    def origins(self) -> list[str]:
        """候选域名（去重保序：生效 > 配置 > 缓存 > 默认）。"""
        out: list[str] = []

        def add(u: str) -> None:
            u = (u or "").rstrip("/")
            if u and u not in out:
                out.append(u)

        add(self._base)
        add(self._config)
        for u in self._urls:
            add(u)
        add(BASE_URL)
        return out

    # ---- 生效域名 ---- #

    def adopt(self, origin: str) -> None:
        """采用上游确认过的域名（探测结果随 bundle 传递时用）。"""
        got = _origin_of(origin)
        if got:
            self._base = got

    # ---- 取数 ---- #

    def page(self, path: str, *, referer: str = "") -> tuple[bytes, str]:
        """抓一个小页面，返回 ``(bytes, 终点 URL)``；按候选依次尝试。"""
        tried: list[str] = []
        last: Optional[BaseException] = None
        for origin in self.origins():
            url = origin + _as_path(path)
            tried.append(url)
            try:
                raw, final = fetch_page(
                    url, policy=self._ctx.retry,
                    referer=referer or (origin + "/"),
                    min_interval=self.min_interval, jitter=self.jitter,
                    read_timeout=self.read_timeout)
            except FetchError as e:
                last = e
                continue
            self._accept(origin, final)
            return raw, final
        raise FetchError(
            f"所有候选域名都失败（{len(tried)} 个）：{'、'.join(tried)}：{last}")

    def page_abs(self, url: str, *, referer: str = "") -> tuple[bytes, str]:
        """抓绝对 URL（只取 path 与 query；域名仍按候选解析）。"""
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        return self.page(path, referer=referer)

    def download(self, path: str, dest: Any, *,
                 on_bytes: Optional[Callable[[int], None]] = None,
                 referer: str = "") -> int:
        """流式下载分包到 ``dest``，按候选依次尝试；返回字节数。"""
        tried: list[str] = []
        last: Optional[BaseException] = None
        for origin in self.origins():
            url = origin + _as_path(path)
            tried.append(url)
            try:
                got = stream_to_file(
                    url, dest, policy=self._ctx.retry,
                    referer=referer or (origin + "/"),
                    min_interval=self.min_interval, jitter=self.jitter,
                    read_timeout=self.read_timeout, on_bytes=on_bytes)
            except FetchError as e:
                last = e
                continue
            self._accept(origin, url)
            return got
        raise FetchError(
            f"所有候选域名都失败（{len(tried)} 个）：{'、'.join(tried)}：{last}")

    # ---- 命中收敛 ---- #

    def _accept(self, origin: str, final_url: str) -> None:
        """请求成功：采用终点 origin（可能与起点不同），更新生效域名与缓存。

        日志两种：请求被**重定向换了域名**（起点 → 终点，含首请求探测），
        或**切换候选**（成功域名与上一个生效域名不同）。
        """
        prev = self._base
        final = _origin_of(final_url) or _origin_of(origin) or origin
        if final != origin:
            self._ctx.log(f"域名已纠正：{origin} → {final}")
        elif prev and prev != final:
            self._ctx.log(f"站点域名切换：{prev} → {final}")
        self._base = final
        self._remember(final)

    def _remember(self, origin: str) -> None:
        """成功者置顶写回缓存；已在首位则不写盘（避免每次请求都落盘）。"""
        if not origin or self._urls[:1] == [origin]:
            return
        self._urls = [origin] + [u for u in self._urls if u != origin]
        self._urls = self._urls[:_URLS_MAX]
        save_known_urls(self._ctx, self._urls)


def _as_path(path: str) -> str:
    """相对路径补前导 ``/``（``51/txt.html`` → ``/51/txt.html``）。"""
    return path if path.startswith("/") else f"/{path}"


# --------------------------------------------------------------------------- #
# 文本 / HTML 小工具
# --------------------------------------------------------------------------- #

def strip_tags(s: str) -> str:
    """去标签 + 反转义 + 压缩空白。"""
    if not s:
        return ""
    t = _TAG_RE.sub("", s)
    t = t.replace("&nbsp;", " ").replace("\u00a0", " ")
    return _html.unescape(t)


def clean_text(s: str) -> str:
    """``strip_tags`` + 折叠内部空白 + 去首尾（含全角空格）。"""
    t = strip_tags(s)
    if not t:
        return ""
    return _SPACES_RE.sub(" ", t).strip()


def strip_edges(s: str) -> str:
    """只去首尾空白（含全角空格），保留行内部结构。"""
    return _EDGE_RE.sub("", s)


def decode_bytes(raw: bytes) -> str:
    """布料猜测编码：UTF-8 → GB18030 → UTF-8(容错)。

    本站 TXT 是 UTF-8 + CRLF，但不同书的打包时间不同，留 GBK 兜底。
    """
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", errors="replace")
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


_DIV_OPEN_RE = re.compile(r"<div\b[^>]*>", re.IGNORECASE)
_DIV_CLOSE_RE = re.compile(r"</div\s*>", re.IGNORECASE)


def div_region(html: str, open_re: re.Pattern) -> str:
    """从 ``open_re`` 命中的 ``<div>`` 起，取到配对的 ``</div>`` 为止。

    做 div 层级配平，避免偷懒用非贪婪 ``.*?</div>`` 时把内部结构切坏。
    """
    m = open_re.search(html)
    if not m:
        return ""
    pos = m.end()
    depth = 1
    while depth:
        nxt_open = _DIV_OPEN_RE.search(html, pos)
        nxt_close = _DIV_CLOSE_RE.search(html, pos)
        if nxt_close is None:
            return html[m.end():]
        if nxt_open is not None and nxt_open.start() < nxt_close.start():
            depth += 1
            pos = nxt_open.end()
            continue
        depth -= 1
        pos = nxt_close.end()
        if depth == 0:
            return html[m.end():nxt_close.start()]
    return html[m.end():]


def div_by_id(html: str, div_id: str) -> str:
    """取 ``<div id="xxx">`` 的内容。"""
    return div_region(
        html,
        re.compile(r'<div\b[^>]*\bid\s*=\s*["\']%s["\'][^>]*>' % div_id,
                   re.IGNORECASE))


def div_by_class(html: str, cls: str) -> str:
    """取 ``<div class="... cls ...">`` 中**第一个**命中的内容。"""
    return div_region(
        html,
        re.compile(r'<div\b[^>]*\bclass\s*=\s*["\'][^"\']*\b%s\b[^"\']*'
                   r'["\'][^>]*>' % re.escape(cls), re.IGNORECASE))


_A_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.DOTALL | re.IGNORECASE)
_HREF_RE = re.compile(r'href\s*=\s*["\']([^"\']*)["\']', re.IGNORECASE)


def anchors(html: str) -> list[tuple[str, str]]:
    """``[(href, text), ...]``；href 已反转义，无 href 的锚点被丢弃。"""
    out: list[tuple[str, str]] = []
    for attrs, inner in _A_RE.findall(html):
        m = _HREF_RE.search(attrs)
        if not m:
            continue
        out.append((_html.unescape(m.group(1)), clean_text(inner)))
    return out


class Tick:
    """按时间节流的进度上报器：每 ``_TICK_SEC`` 秒最多一次，最后一条强制。"""

    __slots__ = ("_last", "_phase", "_total")

    def __init__(self, phase: str, total: int) -> None:
        self._last = 0.0
        self._phase = phase
        self._total = total

    def emit(self, progress: Callable, done: int, current: str = "",
             force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last) < _TICK_SEC:
            return
        self._last = now
        from src.core.console import Progress
        progress(Progress(phase=self._phase, done=done, total=self._total,
                          current=current))


def progress_bytes(progress: Callable, done: int, total: int,
                   got: int, current: str = "") -> None:
    """下载类进度：**用「分包数」驱动百分比**（TXT 端点不给 Content-Length）。

    ``got`` 只是附带的已下载字节；进度条模式由 ``done`` / ``total`` 决定
    （hub 的 count 优先与 ``Progress.percent`` 一致）。
    """
    from src.core.console import Progress
    progress(Progress(phase="download", done=done, total=total,
                      bytes_done=got, current=current))


__all__ = [
    "BASE_URL", "PLUGIN_NS", "DEFAULT_MIN_INTERVAL", "DEFAULT_JITTER",
    "DEFAULT_READ_TIMEOUT", "FetchError",
    "throttle", "reset_throttle", "request_headers",
    "fetch_page", "fetch_bytes", "stream_to_file",
    "SiteResolver", "load_known_urls", "save_known_urls",
    "strip_tags", "clean_text", "strip_edges", "decode_bytes",
    "div_region", "div_by_id", "div_by_class", "anchors",
    "Tick", "progress_bytes",
]
