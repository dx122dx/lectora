# -*- coding: utf-8 -*-
"""资源仓库：URI 解析 + 常驻下载队列 + 缓存 + data URI 解码。

对外主入口：``AssetStore.local(src, token=None, ...) -> Asset | None``。
（``token`` = 本次调用的调用者身份，``TokenLike | None``；环境由 ``Library``
的 assets 根与 URI 注册表提供。）
所有 scheme 分派集中在此——其余模块不判断 scheme。

物理路径：
    assets/cache/{hash}.ext            远程 / 内部 bytes 缓存
    assets/local/{rel}                 本地镜像（sources / plugins / modules 三类）

常驻下载器：
    submit(urls)   入队 + 立即返回；返回实际入队数
    wait(urls)     阻塞直到这批全部完成（成功 / 失败）
    warm(urls)     submit + wait（同步）
    普通 local（allow_download=True）与 warm 共享队列 / worker pool / 进度条。

    进度 sink 显示为 ``image-cache · warm``：
        - 窗口语义：空闲时提交新 URL 会重置 done/total
        - 全部完成时 done == total，随后发一次 ``phase="done"`` 收尾
        - 节流 0.1s
        - 窗口 total < _MIN_BATCH 时**不画进度条**

data URI：
    **不**参与本模块——它是"自包含 payload"，由 render 层内联保留。
"""
from __future__ import annotations
from lectora.core.session import Session

import base64
import queue
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import (IO, TYPE_CHECKING, Any, Iterable, Optional, Protocol,
                    runtime_checkable)

from lectora.utils.console import Progress, ProgressSink, get_logger
from lectora.utils.http import default_http
from lectora.utils.paths import has_dotdot, is_contained
from lectora.components.content.text import short_digest
from .types import ERROR_CODE_MALFORMED, ORIGIN_ASSET
from .uri import ParsedURI, Parser, Response, UriRegistry

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from lectora.components.security import TokenLike

_log = get_logger("resource.asset")


def _is_http_url(u: str) -> bool:
    """是否为下载队列处理的 http(s) URL（其余 scheme 不进队列）。"""
    low = (u or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://")


# =========================================================================== #
# 图片字节原语
# =========================================================================== #

MAX_IMAGE_BYTES = 20 * 1024 * 1024


def looks_like_image(data: bytes) -> bool:
    """按 magic number 粗判是否为图片字节。"""
    if not data:
        return False
    head = data[:16]
    return (
        head[:8] == b"\x89PNG\r\n\x1a\n"
        or head[:3] == b"\xff\xd8\xff"
        or head[:6] in (b"GIF87a", b"GIF89a")
        or (head[:4] == b"RIFF" and data[8:12] == b"WEBP")
        or head[:2] == b"BM"
        or head[:4] == b"\x00\x00\x01\x00"
        or b"<svg" in head.lower()
    )


def sniff_image_ext(data: bytes) -> str:
    """从 magic 推扩展名；未识别 → ``".img"``。"""
    head = data[:16]
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if head[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if head[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if b"<svg" in head.lower():
        return ".svg"
    if head[:2] == b"BM":
        return ".bmp"
    if head[:4] == b"\x00\x00\x01\x00":
        return ".ico"
    return ".img"


def image_cache_name(data: bytes, cache_key: str) -> Optional[str]:
    """cache 文件名（``<sha16><ext>``）；非图片 / 超限 → ``None``。

    命名规则归 core（布局的一部分）；写盘可以走 FS（core 内部）也可以走
    ``open://assets/cache/<name>``（internal 层，见 ``ModuleContext.save_image``）。
    """
    if not data or len(data) > MAX_IMAGE_BYTES:
        return None
    if not looks_like_image(data):
        return None
    ext = sniff_image_ext(data)
    return f"{short_digest(cache_key)}{ext}"


def save_image_bytes(assets_dir: Path | str,
                     data: bytes,
                     cache_key: str) -> Optional[str]:
    """把 ``data`` 落盘到 ``<assets_dir>/cache/{name}``（core 内部直写）。

    返回文件名（不含目录）；失败 / 非图片 / 超限 → ``None``。
    已存在同名文件 → 不重复写，直接返回文件名。
    """
    name = image_cache_name(data, cache_key)
    if not name:
        return None
    dest = Path(assets_dir) / "cache" / name
    if not dest.is_file():
        try:
            # 原子写（同 _download）：避免半截文件被当成有效缓存
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.parent / f".{dest.name}.{threading.get_ident()}.part"
            try:
                tmp.write_bytes(data)
                tmp.replace(dest)
            finally:
                tmp.unlink(missing_ok=True)
        except OSError:
            return None
    return name


def decode_data_uri(src: str) -> Optional[bytes]:
    """``data:<mime>[;base64],<payload>`` → bytes；非 base64 / 格式错误 → None。"""
    if not src or not src.startswith("data:"):
        return None
    head, sep, payload = src[5:].partition(",")
    if not sep or not head or not payload:
        return None
    if not head.endswith(";base64"):
        return None
    try:
        return base64.b64decode(payload, validate=False)
    except Exception:
        return None


# =========================================================================== #
# Asset：一次资源定位的结果
# =========================================================================== #

@dataclass(frozen=True)
class Asset:
    """资源引用 + 读取入口。**不暴露 Path**。

    下游通过以下方法访问实际字节 / 文件流：

        asset.uri            规范化内部 URI（唯一标识）
        asset.name           文件名（basename）
        asset.exists()       是否存在
        asset.read_bytes()   读取全部字节
        asset.open(**kw)     打开文件流
        asset.as_file_url()  ``file://`` URL（导出给 weasyprint 等用）
    """

    uri: str
    _path: Path = field(repr=False)

    # ---- 只读视图 ---- #

    @property
    def name(self) -> str:
        return self._path.name

    def exists(self) -> bool:
        return self._path.is_file()

    # ---- 内容访问 ---- #

    def read_bytes(self) -> bytes:
        return self._path.read_bytes()

    def open(self, **kwargs: Any) -> IO:
        """``open(self._path, **kwargs)``。"""
        return open(self._path, **kwargs)

    def as_file_url(self) -> str:
        """``file:///abs/path``（给 weasyprint 等需要本地 URL 的场景）。"""
        return self._path.as_uri()


# =========================================================================== #
# HTTP 能力协议
# =========================================================================== #

@runtime_checkable
class HttpGetter(Protocol):
    """AssetStore 需要的最小 HTTP 能力：GET → bytes。"""

    def get_bytes(self, url: str, timeout: int = 30,
                  headers: Optional[dict] = None,
                  impersonate: str = "chrome") -> bytes: ...


# =========================================================================== #
# 常量
# =========================================================================== #

_EXT_MAP = {
    ".jpg": ".jpg", ".jpeg": ".jpg", ".png": ".png", ".gif": ".gif",
    ".webp": ".webp", ".svg": ".svg", ".bmp": ".bmp", ".ico": ".ico",
}

_DOWNLOAD_TIMEOUT = 8
_DOWNLOAD_WORKERS = 8
_RESOLVE_DEPTH = 5
_WARM_TICK_SEC = 0.1          # 进度上报节流（秒）
_WAIT_TIMEOUT = 120.0         # wait 默认超时（秒）；负值 = 不限

_MIN_BATCH = 5                # 窗口小于此数不画进度条


def _url_to_cache_name(url: str) -> Optional[str]:
    path_part = url.split("?", 1)[0].split("#", 1)[0]
    ext = Path(path_part).suffix.lower()
    ext = _EXT_MAP.get(ext, ".img")
    return f"{short_digest(url)}{ext}"


def _quote_url(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
        path = urllib.parse.quote(parts.path, safe="/%:@&=+$,;~*'()!-._")
        return urllib.parse.urlunsplit(parts._replace(path=path))
    except ValueError:
        return url





# =========================================================================== #
# AssetStore
# =========================================================================== #

class AssetStore:
    """资源仓库：URI 解析 + 常驻下载器 + 缓存。

    唯一 scheme 分派点：

        get|read|open|json|url-bases://assets/...  → 交 UriRegistry 分派
        ...://content/...                          → 交 UriRegistry 分派
        http(s)://                                 → 常驻下载队列
        其余（data: / mailto: / 无 scheme）        → None

    ``local`` 的返回值是 ``Asset``（uri + 读取入口）——调用方无需关心
    本地 Path，也无需再判断 scheme。
    """

    def __init__(self, assets_dir: str | Path,
                 http: Optional[HttpGetter] = None,
                 registry: Optional[UriRegistry] = None,
                 workers: int = _DOWNLOAD_WORKERS) -> None:
        self.assets_dir: Path = Path(assets_dir)
        self.cache_dir: Path = self.assets_dir / "cache"
        self.local_dir: Path = self.assets_dir / "local"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.http: HttpGetter = http or default_http()
        self.registry: UriRegistry = registry or Session.current().uri_registry

        # ---- 常驻下载器（懒启动） ---- #
        self._dl_workers_n: int = max(1, int(workers))
        self._dl_q: "queue.Queue[Optional[str]]" = queue.Queue()
        self._dl_lock: threading.Lock = threading.Lock()
        self._dl_cond: threading.Condition = threading.Condition(self._dl_lock)
        self._dl_done: set[str] = set()
        self._dl_failed: set[str] = set()
        self._dl_failed_urls: list[str] = []
        self._dl_inflight: set[str] = set()
        self._workers: list[threading.Thread] = []
        self._workers_started: bool = False

        # ---- 进度（窗口语义） ---- #
        self._sink: Optional[ProgressSink] = None
        self._task: Any = None
        self._win_total: int = 0
        self._win_done: int = 0
        self._win_active: bool = False
        self._win_closed: bool = True
        self._win_shown: bool = False
        self._last_emit: float = 0.0

    # ------------------------------------------------------------------ #
    # 公共只读接口
    # ------------------------------------------------------------------ #

    @property
    def img_dir(self) -> Path:
        """向后兼容：指向 cache_dir。"""
        return self.cache_dir

    @property
    def failed_count(self) -> int:
        with self._dl_cond:
            return len(self._dl_failed)

    @property
    def failed_urls(self) -> list[str]:
        with self._dl_cond:
            return list(self._dl_failed_urls)

    def stats(self) -> dict:
        with self._dl_cond:
            return {
                "total": self._win_total,
                "done": self._win_done,
                "failed": len(self._dl_failed),
                "pending": self._dl_q.qsize(),
            }

    # ------------------------------------------------------------------ #
    # 常驻下载器：公开 API
    # ------------------------------------------------------------------ #

    def submit(self, urls: Iterable[str]) -> int:
        """入队 + 立即返回；返回实际入队数（去重 / 已缓存 / 已完成 跳过）。"""
        urls = list(urls or [])
        if not urls:
            return 0
        self._ensure_workers()

        pending: list[str] = []
        seen: set = set()
        with self._dl_cond:
            for u in urls:
                u = str(u or "").strip()
                if not u or u in seen:
                    continue
                # submit 只处理 http(s)；内部 URI 交调用方先 expand
                if not _is_http_url(u):
                    continue
                seen.add(u)
                if u in self._dl_done or u in self._dl_inflight:
                    continue
                if u in self._dl_failed:
                    continue
                name = _url_to_cache_name(u)
                if not name:
                    continue
                if (self.cache_dir / name).is_file():
                    self._dl_done.add(u)
                    continue
                self._dl_inflight.add(u)
                pending.append(u)

            if not pending:
                return 0

            if not self._win_active:
                self._win_total = 0
                self._win_done = 0
                self._win_active = True
                self._win_closed = False
                self._win_shown = False
            self._win_total += len(pending)

            for u in pending:
                self._dl_q.put(u)

        self._emit(force=True)
        return len(pending)

    def wait(self, urls: Iterable[str],
             timeout: Optional[float] = None) -> None:
        """阻塞直到这批 URL 全部完成（成功 / 失败 / 非 http 都算完成）。

        「完成」必须同时减去 ``_dl_failed``：失败项与永不入队的非 http URL
        若留在 pending，每次请求都会挂满 ``_WAIT_TIMEOUT``，把
        ThreadingHTTPServer 的线程池耗光。
        """
        pending = {str(u) for u in urls if u and _is_http_url(u)}
        if not pending:
            return
        if timeout is None:
            timeout = _WAIT_TIMEOUT
        deadline = None if timeout < 0 else time.monotonic() + timeout
        with self._dl_cond:
            while True:
                pending -= self._dl_done
                pending -= self._dl_failed
                if not pending:
                    return
                if deadline is None:
                    self._dl_cond.wait()
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        _log.warning(
                            "图片下载：等待超时（%.0fs），剩余 %d 张",
                            timeout, len(pending))
                        return
                    self._dl_cond.wait(remaining)

    def warm(self, urls: Iterable[str]) -> None:
        """同步：submit + wait。"""
        self.submit(urls)
        self.wait(urls)

    def close(self, *, timeout: float = 1.0) -> None:
        """停掉常驻下载线程（幂等）。

        向队列投递与 worker 等量的哨兵后 join；超时只记 WARNING —— 收尾不能被
        一次卡住的下载拖死（线程本身是 daemon，进程退出不受影响）。
        """
        with self._dl_lock:
            if not self._workers_started:
                return
            self._workers_started = False
            workers = list(self._workers)
            self._workers.clear()
        for _ in workers:
            self._dl_q.put(None)
        deadline = time.monotonic() + max(0.0, timeout)
        for worker in workers:
            worker.join(max(0.0, deadline - time.monotonic()))
        alive = [w.name for w in workers if w.is_alive()]
        if alive:
            _log.warning("图片下载线程未在 %.1fs 内退出：%s", timeout, alive)

    # ------------------------------------------------------------------ #
    # 常驻下载器：内部
    # ------------------------------------------------------------------ #

    def _ensure_workers(self) -> None:
        with self._dl_lock:
            if self._workers_started:
                return
            self._workers_started = True
            for i in range(self._dl_workers_n):
                t = threading.Thread(target=self._dl_worker, daemon=True,
                                     name=f"lgqm-img-dl-{i}")
                t.start()
                self._workers.append(t)

    def _dl_worker(self) -> None:
        while True:
            try:
                u = self._dl_q.get()
            except Exception:
                return
            if u is None:
                return
            name = _url_to_cache_name(u) or "x.img"
            dest = self.cache_dir / name
            try:
                ok = self._download(u, dest)
            except Exception as e:
                _log.debug("下载异常 url=%s err=%s", u, e)
                ok = False
            with self._dl_cond:
                self._dl_inflight.discard(u)
                self._dl_done.add(u)
                if not ok:
                    self._dl_failed.add(u)
                    self._dl_failed_urls.append(u)
                self._win_done += 1
                if self._win_done >= self._win_total:
                    self._win_active = False
                self._dl_cond.notify_all()
            self._emit()

    # ------------------------------------------------------------------ #
    # 进度 sink
    # ------------------------------------------------------------------ #

    def _get_sink(self) -> Optional[ProgressSink]:
        if self._sink is not None:
            return self._sink
        try:
            task = Session.current().tasks.get_or_create(
                "image-cache", "image-cache", title="图片预热",
                persistent=True)
            self._task = task
            self._sink = task.sink
        except Exception:
            return None
        return self._sink

    def _emit(self, force: bool = False) -> None:
        with self._dl_cond:
            active = self._win_active
            total = self._win_total
            done = self._win_done
            needs_close = (not active) and (not self._win_closed)
            shown = self._win_shown

        if needs_close and not shown:
            with self._dl_cond:
                self._win_closed = True
            return

        if not shown and total < _MIN_BATCH:
            return

        sink = self._get_sink()
        if sink is None:
            return

        if needs_close:
            with self._dl_cond:
                self._win_closed = True
                self._win_shown = False
            task, self._task = self._task, None
            self._sink = None
            if task is not None:
                try:
                    Session.current().tasks.finish(task)
                except Exception:
                    pass
            return

        now = time.monotonic()
        if not force and (now - self._last_emit) < _WARM_TICK_SEC:
            return
        self._last_emit = now
        try:
            sink(Progress(phase="warm", done=done, total=total))
            with self._dl_cond:
                self._win_shown = True
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # 下载 / 缓存
    # ------------------------------------------------------------------ #

    def _download(self, url: str, dest: Path) -> bool:
        if dest.is_file():
            return True
        try:
            data = self.http.get_bytes(url, timeout=_DOWNLOAD_TIMEOUT)
        except Exception as e:
            _log.debug("下载失败 url=%s err=%s", url, e)
            return False
        if len(data) > MAX_IMAGE_BYTES or not looks_like_image(data):
            _log.debug("非图片内容 url=%s len=%d", url, len(data))
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            # 原子写：中断若留下截断文件，submit()/exists() 只看 is_file()
            # → 坏文件被永久当成"已缓存"，再也不会重下。
            tmp = dest.parent / f".{dest.name}.{threading.get_ident()}.part"
            try:
                tmp.write_bytes(data)
                tmp.replace(dest)
            finally:
                tmp.unlink(missing_ok=True)
        except OSError as e:
            _log.debug("写盘失败 %s: %s", dest, e)
            return False
        return True

    def _cache_asset(self, name: str) -> Asset:
        """cache 中 ``<name>`` 对应的 Asset。"""
        return Asset(uri=f"get://assets/cache/{name}",
                     _path=self.cache_dir / name)

    def _save_bytes(self, data: bytes, cache_key: str) -> Optional[Asset]:
        name = save_image_bytes(self.assets_dir, data, cache_key)
        if not name:
            return None
        return self._cache_asset(name)

    def _inflight(self, url: str) -> bool:
        """``url`` 是否**正在下载**（本次入队之外的另一条请求 / 预热的队）。"""
        with self._dl_cond:
            return url in self._dl_inflight

    def _cache_http(self, url: str, allow_download: bool) -> Optional[Asset]:
        name = _url_to_cache_name(url)
        if not name:
            return None
        asset = self._cache_asset(name)
        if asset.exists():
            return asset
        if not allow_download:
            return None
        # 一个都没入队（非 http / 已缓存 / 已失败）时不必等待，
        # 否则每次都要等到超时才返回。
        #
        # 「别人正在下载」**必须等**：``submit`` 对在途 URL 返回 0（去重），
        # 此时直接判 ``asset.exists()`` 读到的是「还在下载」→ 同一张图被并发
        # 请求 / 预热刚入队时，先到的那条请求拿到 404。
        if self.submit([url]) or self._inflight(url):
            self.wait([url])
        if not asset.exists():
            _log.debug("图片未取到（下载失败 / 非图片 / 超时）url=%s", url)
            return None
        return asset

    # ------------------------------------------------------------------ #
    # 本地化入口
    # ------------------------------------------------------------------ #

    def local(self, src: str, token: "TokenLike | None" = None, *,
              allow_download: bool = True,
              depth: int = _RESOLVE_DEPTH) -> Optional[Asset]:
        """把 ``src`` 解析为本地 ``Asset``，或 ``None``。

        分派：

        - ``http(s)://``                     → 常驻下载队列
        - ``get|read|open|json|url-bases://assets/...``
          ``...://content/...``              → 交 registry
        - 其余（data: / mailto: / 无 scheme）→ ``None``
        """
        s = (src or "").strip()
        if not s:
            return None

        low = s.lower()
        if low.startswith("http://") or low.startswith("https://"):
            return self._cache_http(_quote_url(s), allow_download)

        parsed = Parser.parse(s)
        if parsed.origin_type in ("assets", "content"):
            if parsed.origin_type == "assets":
                fast = self._try_cache_fastpath(parsed, s, token)
                if fast is not None:
                    return fast
            return self._local_internal(s, token, allow_download, depth)

        return None

    def _try_cache_fastpath(self, parsed: ParsedURI, uri: str,
                            token: "TokenLike | None") -> Optional[Asset]:
        """``get://assets/cache/<rel>`` → 直接本地 Asset（命中缓存时）。

        ``<rel>`` 完全由调用方决定（单段文件名 / 多段路径均可）；此处
        **先经 registry 鉴权**（唯一鉴权入口 ``SecurityManager.check``），
        再做与 VFS 同口径的归一 / 包含性检查，最后判 FS 命中。
        """
        if parsed.runner != "get" or parsed.origin_type != "assets":
            return None
        # 只看语法层的 path（不做 origin 解析）：命中缓存就直接给 Asset。
        rel = (parsed.path or "").strip().lstrip("/")
        if not rel.startswith("cache/"):
            return None
        rel = rel[len("cache/"):]
        if not rel or "$" in rel or "@" in rel:
            return None
        # Windows 的 `\` 也是分隔符：先归一，再拦绝对路径 / 盘符 / `..`
        rel = rel.replace("\\", "/")
        if rel.startswith("/") or ":" in rel.split("/")[0]:
            return None
        if has_dotdot(rel):
            return None
        # 鉴权唯一入口是 resolve：这里不自行判断权限。
        resp = self.registry.resolve(uri, token=token)
        if not resp.ok:
            _log.debug("cache fastpath 未通过鉴权 uri=%s", uri)
            return None
        if resp.kind == "open" and resp.data is not None:
            try:
                resp.data.close()       # 只要鉴权结论，内容不在这里消费
            except Exception:           # noqa: BLE001（尽力而为）
                pass
        path = (self.cache_dir / rel).resolve()
        if not path.is_file() or not is_contained(path, self.cache_dir):
            return None
        return Asset(uri=f"get://assets/cache/{rel}", _path=path)

    def _local_internal(self, uri: str, token: "TokenLike | None",
                        allow_download: bool,
                        depth: int) -> Optional[Asset]:
        if depth <= 0:
            _log.warning("local 深度超限: %s", uri)
            return None

        resp = self.registry.resolve(uri, token=token)
        if not resp.ok:
            info = resp.data if isinstance(resp.data, dict) else {}
            _log.debug("local 失败 uri=%s err=%s",
                       uri, info.get("message", ""))
            return None

        return self._resp_to_asset(resp, token, allow_download, depth)

    def resolve_as_asset(self, src: str, token: "TokenLike | None" = None, *,
                         allow_download: bool = True,
                         depth: int = _RESOLVE_DEPTH
                         ) -> tuple[Response, Optional[Asset]]:
        """resolve + 落盘；返回 ``(Response, Asset | None)``。

        与 ``local`` 的区别：**同时返回** ``Response``，让调用方能看到
        失败详情（``resp.data["code"]`` / ``resp.data["message"]``：
        "未授权" / "文件不存在" / runner 报错）并据此决定 HTTP 状态码。
        ``local`` 把错误吞掉只返回 ``None``。

        - ``http(s)://`` 短路径：等价 ``local``（走下载队列）
        - 其余：交 ``registry.resolve``（鉴权 + 分派）；``resp.ok`` 为假
          时 ``asset`` 恒为 ``None``
        - ``resp.ok`` 为真但落盘失败（图 404 / 非图片 / url-bases 全败）
          → ``asset=None``，``resp`` 仍是成功响应
        """
        s = (src or "").strip()
        if not s:
            return Response.fail(
                ERROR_CODE_MALFORMED, "空 URI",
                origin=ORIGIN_ASSET), None
        low = s.lower()
        if low.startswith("http://") or low.startswith("https://"):
            asset = self._cache_http(_quote_url(s), allow_download)
            return Response(kind="url", data=s), asset
        resp = self.registry.resolve(s, token=token)
        if not resp.ok:
            return resp, None
        asset = self._resp_to_asset(resp, token, allow_download, depth)
        return resp, asset

    def _resp_to_asset(self, resp: Response, token: "TokenLike | None",
                       allow_download: bool,
                       depth: int) -> Optional[Asset]:
        """把 Response 转为本地 Asset。

        - ``open``  → 读 IO 内容落盘 cache（文件类内容的统一形态）
        - ``bytes`` → 落盘 cache
        - ``url``   → 递归 ``local``（可能是 http 或另一个内部 URI）
        - ``urls``  → 逐个试 ``local``，命中即返回
        - 其余 kind → ``None``（value / json / content 都不是文件）
        """
        if resp.kind == "open":
            key = resp.uri.raw if resp.uri else ""
            try:
                with resp.data as f:
                    return self._save_bytes(f.read(), key)
            except (OSError, ValueError) as e:
                _log.debug("读取失败 uri=%s err=%s", key, e)
                return None
        if resp.kind == "bytes":
            key = resp.uri.raw if resp.uri else ""
            return self._save_bytes(resp.data, key)
        if resp.kind == "url":
            return self.local(resp.data, token,
                              allow_download=allow_download, depth=depth - 1)
        if resp.kind == "urls":
            for u in (resp.data or []):
                got = self.local(u, token,
                                 allow_download=allow_download,
                                 depth=depth - 1)
                if got:
                    return got
            return None
        return None

    # ------------------------------------------------------------------ #
    # 预热收集
    # ------------------------------------------------------------------ #

    def expand(self, src: str, token: "TokenLike | None" = None, *,
               depth: int = _RESOLVE_DEPTH) -> list[str]:
        """把 ``src`` 展开为候选 http URL 列表（供预热收集）。

        - ``http(s)://``                   → ``[s]``
        - ``...://assets/...`` / ``...://content/...`` → 交 registry 展开
        - 其余（data: / mailto: / 无 scheme / ...）→ ``[]``
        """
        s = (src or "").strip()
        if not s:
            return []
        low = s.lower()
        if low.startswith("http://") or low.startswith("https://"):
            return [_quote_url(s)]

        parsed = Parser.parse(s)
        if parsed.origin_type not in ("assets", "content"):
            return []
        if depth <= 0:
            return []

        resp = self.registry.resolve(s, token=token)
        if not resp.ok:
            return []
        if resp.kind == "urls":
            out: list[str] = []
            for u in (resp.data or []):
                out.extend(self.expand(u, token, depth=depth - 1))
            return out
        if resp.kind == "url":
            return [resp.data]
        return []

    # ------------------------------------------------------------------ #
    # 本地缓存命中查询（**不**触发下载）
    # ------------------------------------------------------------------ #

    def is_cached(self, src: str, token: "TokenLike | None" = None, *,
                  depth: int = _RESOLVE_DEPTH) -> Optional[Asset]:
        """只查缓存（``allow_download=False``）；语义同 ``local``。"""
        return self.local(src, token, allow_download=False, depth=depth)


__all__ = [
    # 图片字节工具
    "MAX_IMAGE_BYTES", "looks_like_image", "sniff_image_ext",
    "save_image_bytes", "decode_data_uri",
    # 数据类 & 协议 & Store
    "Asset", "HttpGetter", "AssetStore",
]