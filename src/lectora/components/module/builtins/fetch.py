# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置 source：抓取类（get-repo / get-web / scrap-web）。

所有模块 io 用 builtin: 前缀 kind。
"""
from __future__ import annotations

import json
import queue
import re
import shutil
import tarfile
import tempfile
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any, Required, TypedDict, Unpack

from lectora.utils.text import resolve_url, strip_tags
from lectora.utils.console import get_logger, stage
from lectora.utils.http import transport_errors
from .. import bundle as B
from ..bundle import Bundle, BundleGroup
from ..context import ModuleContext
from ..module import Module, ModuleManifest
from ..params import Param
from ..policy import ParallelPolicy, RetryPolicy
from lectora.components.pipeline.executor import retry_call
from lectora.components.pipeline.guards import only_as_group, optional_as_group
from lectora.typecheck import FreeDict, is_meta

_log = get_logger("builtins.fetch")


class TreeEntry(TypedDict):
    """tree API 单个条目里本模块取用的键。

    响应还带 ``mode`` / ``sha`` / ``size`` / ``url``，这里不读就不写进契约：
    ``is_meta`` 对未知键放行，写全反而会对合法响应报错。
    """
    path: str
    type: str


# =========================================================================== #
# get-repo
# =========================================================================== #

_READ_TIMEOUT = 5.0
_HANG_TIMEOUT = 30.0
_MIN_PART = 4 * 1024 * 1024
_TICK = 0.05                # 进度上报最小间隔（秒）；与 rich 30fps 对齐
_CHUNK = 32 * 1024          # 单线程下载读取块大小；read1 有数据即返回
_PART_CHUNK = 64 * 1024     # 分片流式读取块大小
_ARCHIVE_RE = re.compile(
    r"^https?://codeload\.github\.com/"
    r"([^/]+/[^/]+)/tar\.gz/(?:refs/heads/)?(.+?)/?$")


def _workers(params: '_GetRepoParams') -> int:
    v = params.get("max_workers")
    try:
        n = int(v) if v is not None else 8
    except (TypeError, ValueError):
        n = 8
    return max(1, min(n, 64))


class _Workers:
    """并发作业共享的账本：计数与错误同锁累加，渲染只读计数。"""

    def __init__(self) -> None:
        self.lock: threading.Lock = threading.Lock()
        self.done: int = 0
        self.errors: list[str] = []

    def finish(self) -> None:
        with self.lock:
            self.done += 1

    def fail(self, message: str, *, count: bool = False) -> None:
        with self.lock:
            self.errors.append(message)
            if count:
                self.done += 1


def _run_workers(*, ctx: ModuleContext[Any], label: str, total: int,
                 workers: int, jobs: "queue.Queue[Any]",
                 run_one: Callable[[Any], None], state: _Workers) -> None:
    """起 worker 线程 + 心跳线程跑完 ``jobs``；Ctrl-C 先收敛线程再重抛。

    产物落盘由 ``run_one`` 自负：这里只负责并发调度、进度与中断收敛。
    """

    def worker() -> None:
        while True:
            try:
                job = jobs.get_nowait()
            except queue.Empty:
                return
            run_one(job)

    threads = [threading.Thread(target=worker, daemon=True)
               for _ in range(workers)]
    stop_tick = threading.Event()

    def tick() -> None:
        while not stop_tick.is_set():
            time.sleep(_TICK)
            with state.lock:
                d = state.done
            st.update(done=d)

    with stage(ctx.progress, label, total=total) as st:
        pt = threading.Thread(target=tick, daemon=True)
        pt.start()
        try:
            for t in threads:
                t.start()
            for t in threads:
                while t.is_alive():
                    t.join(timeout=0.2)
        except KeyboardInterrupt:
            for t in threads:
                t.join(timeout=2.0)
            stop_tick.set()
            raise
        stop_tick.set()
        pt.join(timeout=5)


def _unlink(p: Path) -> None:
    """删除半成品；不存在即跳过（Windows 文件被占用等 OSError 一律容忍）。"""
    try:
        p.unlink(missing_ok=True)
    except OSError:
        pass


def _download_single(url: str, dest: Path, ctx: ModuleContext) -> None:
    retry_call(
        ctx.retry,
        lambda: _download_once(url, dest, ctx),
        retry_on=transport_errors(),
        # 半成品一律清掉（Ctrl-C 也走 on_error：retry_call 对非重试异常同样回调）
        on_error=lambda e: _unlink(dest),
        on_retry=lambda i, e, w: ctx.log.info(
            f"⚠ 下载中断（{e}），{w:.1f}s 后重试…"),
    )


def _download_once(url: str, dest: Path, ctx: ModuleContext) -> None:
    """单线程流式下载（经 ``ctx.http``：复用 Session 与统一请求头）。

    ``timeout=_HANG_TIMEOUT``：curl 侧是"低速窗口"、urllib 侧是每次读超时 ——
    都只惩罚"长时间无数据"，不掐断慢速但持续的下载。节流与收尾帧由
    :class:`~lectora.utils.console.Stage` 负责。
    """
    _log.debug("单线程 GET %s → %s", url, dest)
    got = 0

    with ctx.http.open_stream(url, timeout=_HANG_TIMEOUT) as resp:
        total = int(resp.header("content-length") or 0)
        _log.debug("单线程 %s（%s）",
                   "已开始" if total else "长度未知",
                   f"{total / 1048576:.1f} MB" if total else "—")

        with stage(ctx.progress, "下载", bytes_total=total) as st:
            with open(dest, "wb") as fh:
                for chunk in resp.chunks(_CHUNK):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    got += len(chunk)
                    st.update(bytes_done=got)


def _try_multipart(url: str, dest: Path, label: str, workers: int,
                   ctx: ModuleContext) -> bool:
    size, supports = ctx.http.probe_range(url, timeout=15)
    if size < _MIN_PART or not supports:
        return False
    ctx.log.info(f"分块下载（{label}{workers} 线程，{size / 1048576:.1f} MB）")
    try:
        _multipart(url, dest, size, workers, ctx)
        return True
    except KeyboardInterrupt:
        raise
    except Exception as ex:
        ctx.log.info(f"分块失败（{ex}），回退单线程")
        _unlink(dest)
        return False


def _multipart(url: str, dest: Path, size: int, workers: int,
               ctx: ModuleContext) -> None:
    """多线程分片下载。

    每个分片流式写盘（不把整段读进内存），逐块更新 ``done_bytes[i]``，
    使 tick 线程能实时汇总进度；否则每个分片"从 0 直接跳到满"，
    进度条长时间不动。
    """
    part_dir = dest.parent / (dest.name + ".parts")
    part_dir.mkdir(parents=True, exist_ok=True)
    n = max(1, workers)
    chunk = max(1, (size + n - 1) // n)
    ranges: list[tuple[int, int]] = []
    pos = 0
    while pos < size:
        end = min(pos + chunk - 1, size - 1)
        ranges.append((pos, end))
        pos = end + 1
    parts = [part_dir / f"part_{i:03d}" for i in range(len(ranges))]
    done_bytes = [0] * len(ranges)
    errors: list[str] = []
    lock = threading.Lock()
    stop = threading.Event()

    def worker(i: int, s: int, e: int) -> None:
        if stop.is_set():
            return
        _log.debug("分片 GET %s [%d-%d] → part_%03d", url, s, e, i)
        try:
            h = {"Range": f"bytes={s}-{e}"}
            with ctx.http.open_stream(url, timeout=_READ_TIMEOUT,
                                      headers=h) as resp:
                total_part = e - s + 1
                got_part = 0
                with open(parts[i], "wb") as fh:
                    for piece in resp.chunks(_PART_CHUNK):
                        if stop.is_set():
                            return
                        if not piece:
                            continue
                        fh.write(piece)
                        got_part += len(piece)
                        with lock:
                            done_bytes[i] = got_part
                if got_part != total_part:
                    with lock:
                        errors.append(
                            f"Part {i}: 长度不符 "
                            f"({got_part}/{total_part})")
        except Exception as ex:
            _log.debug("分片 %d 失败: %s", i, ex, exc_info=True)
            with lock:
                errors.append(f"Part {i}: {ex}")

    threads = [threading.Thread(target=worker, args=(i, s, e), daemon=True)
               for i, (s, e) in enumerate(ranges)]
    stop_tick = threading.Event()

    def tick() -> None:
        while not stop_tick.is_set():
            time.sleep(_TICK)
            with lock:
                got = sum(done_bytes)
            st.update(bytes_done=got)

    # size 由 probe_range 拿到，Stage 首帧直接进入 bytes 模式
    with stage(ctx.progress, "分块下载", bytes_total=size) as st:
        for t in threads:
            t.start()
        pt = threading.Thread(target=tick, daemon=True)
        pt.start()
        try:
            for t in threads:
                while t.is_alive():
                    t.join(timeout=0.2)
        except KeyboardInterrupt:
            stop.set()
            for t in threads:
                t.join(timeout=2.0)
            stop_tick.set()
            raise
        stop_tick.set()
        pt.join(timeout=5)
    if errors:
        # 失败也要清分片：否则回退单线程成功后，part_dir 与半截分片
        # 会永久留在临时目录。
        _cleanup_parts(parts, part_dir)
        raise RuntimeError(f"分块下载失败: {errors[0]}")
    with open(dest, "wb") as out:
        for p in parts:
            out.write(p.read_bytes())
    _cleanup_parts(parts, part_dir)
    _log.debug("_multipart 完成 url=%s size=%d parts=%d",
               url, size, len(ranges))


def _cleanup_parts(parts: list[Path], part_dir: Path) -> None:
    """删除分片文件与分片目录（成功 / 失败路径共用）。"""
    for p in parts:
        _unlink(p)
    try:
        part_dir.rmdir()
    except OSError:
        pass


def _extract(tarball: Path, target: Path, content_subdir: str,
             ctx: ModuleContext) -> int:
    ctx.log.info(f"解压 {content_subdir}/ …")
    n_md = 0
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    with tarfile.open(tarball, "r:gz") as tf:
        members = tf.getmembers()
        prefix = None
        for m in members:
            if m.isdir() and m.name.count("/") == 0:
                prefix = m.name
                break
        if prefix is None:
            raise RuntimeError("压缩包顶层目录无法识别")
        cd = content_subdir.rstrip("/")
        rel_prefix = f"{prefix}/{cd}"
        for m in members:
            if not (m.name.startswith(rel_prefix + "/")
                    or m.name == rel_prefix):
                continue
            sub = m.name[len(prefix):].lstrip("/")
            if sub.startswith(cd + "/"):
                sub = sub[len(cd) + 1:]
            elif sub == cd:
                continue
            if not sub:
                continue
            # tar 记录名是纯文本：`..` / `\` / 绝对路径一律先拦，再做
            # 包含性检查 —— 否则 `prefix/content/../../evil.md` 会写出
            # target 之外（archive_url 可能来自第三方镜像）。
            sub = sub.replace("\\", "/")
            if sub.startswith("/") or ".." in sub.split("/"):
                _log.warning("跳过越界 tar 成员 %s", m.name)
                continue
            out = target / sub
            resolved = out.resolve()
            if resolved != root and root not in resolved.parents:
                _log.warning("跳过越界 tar 成员 %s", m.name)
                continue
            if m.isdir():
                out.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                out.parent.mkdir(parents=True, exist_ok=True)
                fp = tf.extractfile(m)
                if fp is None:
                    continue
                with fp as src, open(out, "wb") as fh:
                    shutil.copyfileobj(src, fh)
                if out.name.endswith(".md"):
                    n_md += 1
    return n_md


def _fetch_tree(repo: str, branch: str, ctx: ModuleContext) -> list[TreeEntry]:
    q = urllib.parse.quote(branch, safe="")
    url = (f"https://api.github.com/repos/{repo}/git/trees/{q}?recursive=1")
    _log.debug("tree API %s", url)
    # UA 由 HttpHelper 统一附加（lectora.utils.http._BROWSER_UA）
    headers = {"Accept": "application/vnd.github+json"}
    text = retry_call(
        ctx.retry,
        lambda: ctx.http.get_text(url, timeout=60, headers=headers),
        on_retry=lambda i, e, w: ctx.log.info(
            f"⚠ tree API 失败（{e}），{w:.1f}s 后重试…"),
    )
    data = json.loads(text)
    tree = data.get("tree") if isinstance(data, dict) else None
    if not isinstance(tree, list):
        detail = data.get("message", text[:200]) if isinstance(
            data, dict) else text[:200]
        raise RuntimeError(f"tree API 错误：{detail}")
    for i, entry in enumerate(tree):
        if not is_meta(entry, TreeEntry):
            raise RuntimeError(
                f"tree API 第 {i} 项结构异常：{repr(entry)[:200]}")
    return tree


class _FetchApiKwargs(TypedDict, total=False):
    """``_fetch_api`` 的可选入参：``repo`` / ``branch`` 缺省时从 ``archive_url`` 解析。

    ``archive_url`` 在 api 策略里是可选的来源，只有 tarball 策略必须显式给。
    """

    archive_url: str
    repo: str
    branch: str


def _fetch_api(content_subdir: str, target: Path, workers: int,
               ctx: ModuleContext,
               **kw: Unpack[_FetchApiKwargs]) -> int:
    archive_url = kw.get("archive_url") or ""
    repo = kw.get("repo") or ""
    branch = kw.get("branch") or ""
    if not repo or not branch:
        m = _ARCHIVE_RE.match(archive_url)
        if m:
            repo = repo or m.group(1)
            branch = branch or m.group(2)
    if not repo or not branch:
        raise ValueError("strategy=api 需要 repo / branch 参数")
    ctx.log.info(f"查询 {repo}@{branch} 目录树 …")
    tree = _fetch_tree(repo, branch, ctx)
    prefix = content_subdir.rstrip("/") + "/"
    # queue.Queue：多线程按序取任务，不必自己拿锁（list.pop(0) 还是 O(n²)）
    blobs: queue.Queue[tuple[str, str]] = queue.Queue()
    for e in tree:
        if (e.get("type") == "blob"
                and e.get("path", "").startswith(prefix)):
            blobs.put((e["path"], e["path"][len(prefix):]))
    if blobs.empty():
        raise RuntimeError(f"未找到 {content_subdir}/ 内容")
    total = blobs.qsize()
    ctx.log.info(f"命中 {total} 个文件")
    base = f"https://raw.githubusercontent.com/{repo}/{branch}/"
    state = _Workers()

    def run_one(job: tuple[str, str]) -> None:
        path, rel = job
        url = base + urllib.parse.quote(path, safe="/%")
        try:
            data = ctx.http.get_bytes(url, timeout=30)
            out = target / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
        except Exception as ex:
            # 失败不计入 done：调用方用 done 判断「抓到几个文件」
            state.fail(f"{rel}: {ex}")
            return
        state.finish()

    _run_workers(ctx=ctx, label="拉取文件", total=total, workers=workers,
                 jobs=blobs, run_one=run_one, state=state)
    if state.errors and len(state.errors) == total:
        raise RuntimeError(f"全部失败：{state.errors[0]}")
    if state.errors:
        ctx.log.info(f"⚠ {len(state.errors)} 个失败（已忽略）")
    _log.debug(
        "_fetch_api 完成 repo=%s branch=%s dir=%s 命中=%d 成功=%d 失败=%d",
        repo, branch, content_subdir, total, state.done,
        len(state.errors))
    return state.done


@optional_as_group()
def _run_get_repo(group: BundleGroup[Any] | None,
                  ctx: ModuleContext[_GetRepoParams]) -> Bundle:
    params = ctx.params
    archive_url = str(params.get("archive_url") or "")
    if not archive_url:
        raise ValueError("get-repo 缺少 archive_url")
    strategy = str(params.get("strategy") or "tarball").lower()
    content_subdir = str(params.get("content_dir") or "content")
    mirror_url = str(params.get("mirror_url") or "")
    workers = _workers(params)
    tmp = Path(tempfile.mkdtemp(prefix="lgqm_get_repo_"))
    target = tmp / "_content"
    try:
        if strategy == "api":
            n_md = _fetch_api(
                content_subdir, target, workers, ctx,
                archive_url=archive_url,
                repo=params.get("repo") or "",
                branch=params.get("branch") or "")
        else:
            tarball = tmp / "src.tar.gz"
            if not (mirror_url and _try_multipart(
                    mirror_url, tarball, "镜像，", workers, ctx)):
                if not _try_multipart(
                        archive_url, tarball, "", workers, ctx):
                    ctx.log.info("单线程下载…")
                    _download_single(archive_url, tarball, ctx)
            n_md = _extract(tarball, target, content_subdir, ctx)
            _unlink(tarball)
    except BaseException:
        # 含 KeyboardInterrupt：半截 tarball（可达 GB 级）与临时目录
        # 必须一并回收。
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return Bundle(data=target,
                  meta={"kind": B.BUILTIN_DIRECTORY, "n_md": n_md})


class _GetRepoParams(TypedDict, total=False):
    archive_url: Required[str]
    mirror_url: str
    content_dir: str
    repo: str
    branch: str
    strategy: str
    max_workers: int
    retry: FreeDict


GET_REPO = Module(
    manifest=ModuleManifest(
        id="get-repo",
        name="下载仓库",
        io={B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_DIRECTORY},
        description="下载 GitHub 仓库 content_dir/ 到临时目录",
        params=_GetRepoParams,
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=3, delay=2.0),
    ),
    run=_run_get_repo,
)


# =========================================================================== #
# get-web
# =========================================================================== #

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>",
                       re.DOTALL | re.IGNORECASE)


def _html_title(html: str) -> str:
    """从 HTML 中粗提 <title>，做常见分隔符裁剪。

    例如 ``"XXX - 灰机wiki"`` → ``"XXX"``。
    """
    m = _TITLE_RE.search(html or "")
    if not m:
        return ""
    t = strip_tags(m.group(1))
    for sep in (" - ", " – ", " | ", " — ", " · "):
        if sep in t:
            t = t.split(sep)[0].strip()
            break
    return t


@optional_as_group()
def _run_get_web(group: BundleGroup[Any] | None,
                 ctx: ModuleContext[_GetWebParams]) -> Bundle:
    url = str(ctx.params.get("url") or "")
    if not url:
        raise ValueError("get-web 需要 params.url")
    timeout = max(5, int(ctx.params.get("timeout") or 30))
    headers = dict(ctx.params.get("headers") or {})

    def fetch_once() -> str:
        reset = getattr(ctx.http, "reset_session", None)
        if callable(reset):
            try:
                reset()
            except Exception:            # noqa: BLE001：重置失败不阻断本次抓取
                pass
        page = ctx.http.get_text(url, timeout=timeout,
                                 headers=headers or None)
        if not page:
            raise RuntimeError("空响应")
        return page

    html = retry_call(
        ctx.retry, fetch_once,
        on_retry=lambda i, e, w: ctx.log.info(
            f"⚠ 抓取失败（{e}），{w:.1f}s 后重试…"))

    tmp = Path(tempfile.mkdtemp(prefix="lgqm_get_web_"))
    try:
        (tmp / "page.html").write_text(html, encoding="utf-8")
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    title = _html_title(html)
    ctx.log.info(f"已抓取 {len(html)} 字节" + (f"，title={title!r}" if title else ""))
    _log.debug("get-web url=%s size=%d title=%r", url, len(html), title)
    return Bundle(data=tmp,
                  meta={"kind": B.BUILTIN_DIRECTORY, "n_html": 1,
                        "pages": {"": {"url": url, "title": title}}})


class _GetWebParams(TypedDict, total=False):
    url: Required[str]
    headers: dict[str, str]
    timeout: int
    retry: FreeDict


GET_WEB = Module(
    manifest=ModuleManifest(
        id="get-web",
        name="抓取单页",
        io={B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_DIRECTORY},
        description="抓取 params.url 指定的单页内容",
        params=_GetWebParams,
        parallel=ParallelPolicy(mode="raw", exclusive=True),
        retry=RetryPolicy(max_times=6, delay=2.0),
    ),
    run=_run_get_web,
)


# =========================================================================== #
# scrap-web
# =========================================================================== #

def _scrap_meta(rec: FreeDict) -> dict[str, str | int | float]:
    """只留标量键：列表 / 嵌套结构没有下游读者，塞进 meta 只会膨胀。"""
    return {k: v for k, v in rec.items() if isinstance(v, (str, int, float))}


@only_as_group(kind=B.BUILTIN_PATH, data=dict | str,
               msg="scrap-web 需要 path 组（每项 data 是 dict 或 str）")
def _run_scrap_web(group: BundleGroup[FreeDict | str],
                   ctx: ModuleContext[_ScrapWebParams]) -> Bundle:
    items: list[FreeDict | str] = [b.data for b in group.items]
    params = ctx.params
    workers = max(1, min(int(params.get("workers") or 4), 16))
    delay = max(0.0, float(params.get("delay") or 0.0))
    timeout = max(5, int(params.get("timeout") or 30))
    tmp = Path(tempfile.mkdtemp(prefix="lgqm_scrap_"))
    total = len(items)
    state = _Workers()
    pages: dict[str, FreeDict] = {}
    jobs: queue.Queue[tuple[int, FreeDict | str]] = queue.Queue()
    for idx, rec in enumerate(items):
        jobs.put((idx, rec))

    def run_one(job: tuple[int, FreeDict | str]) -> None:
        idx, rec = job
        if isinstance(rec, str):
            link, wiki_base = rec, ""
        else:
            link = str(rec.get("link") or "")
            wiki_base = str(rec.get("wiki_base") or "")
        if not link:
            state.finish()
            return
        url = resolve_url(link, wiki_base)
        try:
            html = ctx.http.get_text(url, timeout=timeout)
        except Exception as ex:
            _log.debug("scrap-web 失败 url=%s err=%s", url, ex)
            # done 表示「处理过的链接数」，失败也算处理过
            state.fail(f"{link}: {ex}", count=True)
            return
        name = f"{idx + 1:04d}"
        out_dir = tmp / name
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "page.html").write_text(html, encoding="utf-8")
        with state.lock:
            if isinstance(rec, dict):
                pages[name] = _scrap_meta(rec)
        state.finish()
        if delay:
            time.sleep(delay)

    _run_workers(ctx=ctx, label="抓取页面", total=total, workers=workers,
                 jobs=jobs, run_one=run_one, state=state)
    if state.errors:
        ctx.log.info(f"⚠ {len(state.errors)} 个链接抓取失败")
    ctx.log.info(f"已抓取 {state.done}/{total}")
    _log.debug("scrap-web 完成 total=%d done=%d errors=%d",
               total, state.done, len(state.errors))
    return Bundle(data=tmp,
                  meta={"kind": B.BUILTIN_DIRECTORY,
                        "n_html": state.done, "errors": state.errors,
                        "pages": pages})


class _ScrapWebParams(TypedDict, total=False):
    workers: int
    delay: float
    timeout: int
    retry: FreeDict


SCRAP_WEB = Module(
    manifest=ModuleManifest(
        id="scrap-web",
        name="批量抓取",
        io={B.BUILTIN_PATH: B.BUILTIN_DIRECTORY},
        description="并发抓取 links 列表，产出目录",
        params=_ScrapWebParams,
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=3, delay=2.0),
    ),
    run=_run_scrap_web,
)


__all__ = ["GET_REPO", "GET_WEB", "SCRAP_WEB"]