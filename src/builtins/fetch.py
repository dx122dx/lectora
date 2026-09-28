# -*- coding: utf-8 -*-
"""内置 source：抓取类（get-repo / get-web / scrap-web）。

所有模块 io 用 builtin: 前缀 kind。
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

from ..core import types as B
from ..core.console import Progress, get_logger
from ..core.retry import RetryPolicy
from ..core.types import Bundle
from ..module.module import Module, ModuleManifest

_log = get_logger("builtins.fetch")


# =========================================================================== #
# get-repo
# =========================================================================== #

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
       "AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/120.0.0.0 Safari/537.36")
_READ_TIMEOUT = 5.0
_HANG_TIMEOUT = 30.0
_MIN_PART = 4 * 1024 * 1024
_TICK = 0.05                # 进度上报最小间隔（秒）；与 rich 30fps 对齐
_CHUNK = 32 * 1024          # 单线程下载读取块大小；read1 有数据即返回
_PART_CHUNK = 64 * 1024     # 分片流式读取块大小
_ARCHIVE_RE = re.compile(
    r"^https?://codeload\.github\.com/"
    r"([^/]+/[^/]+)/tar\.gz/(?:refs/heads/)?(.+?)/?$")


def _workers(params: dict) -> int:
    v = params.get("max_workers")
    try:
        n = int(v) if v is not None else 8
    except (TypeError, ValueError):
        n = 8
    return max(1, min(n, 64))


def _unlink(p: Path) -> None:
    """删除半成品；不存在即跳过（Windows 文件被占用等 OSError 一律容忍）。"""
    try:
        p.unlink(missing_ok=True)
    except OSError:
        pass


def _download_single(url: str, dest: Path, ctx) -> None:
    policy = ctx.retry
    attempts = policy.max_attempts()
    last: Optional[Exception] = None
    for i in range(1, attempts + 1):
        try:
            _download_once(url, dest, ctx)
            return
        except KeyboardInterrupt:
            _unlink(dest)
            raise
        except (socket.timeout, urllib.error.URLError,
                ConnectionError, OSError) as e:
            last = e
            _unlink(dest)
            if i < attempts:
                wait = policy.delay_for(i)
                ctx.log(f"⚠ 下载中断（{e}），{wait:.1f}s 后重试…")
                try:
                    time.sleep(wait)
                except KeyboardInterrupt:
                    raise
    raise last if last else RuntimeError("下载失败")


def _download_once(url: str, dest: Path, ctx) -> None:
    """单线程下载。

    关键：
        - 使用 ``_CHUNK = 32KB``，粒度细；
        - 优先用 ``resp.read1`` —— 只要 socket 有数据就返回（最多 n 字节），
          不等缓冲填满；慢速网络下也能按实际到达速率上报；
        - ``_TICK = 0.05`` 节流，上限 20fps，与 rich 刷新率对齐；
        - **首帧只在明确知道 total 时上报**：若 ``Content-Length`` 缺失
          （镜像 / chunked 编码），首帧 0/0 会被 rich_sink 判定为 count
          模式并锁死 mode，导致后续"字节数"被当成"项数"显示。
    """
    _log.debug("单线程 GET %s → %s", url, dest)
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    last_tick = 0.0
    got = 0
    total = 0
    hang: Optional[float] = None

    with urllib.request.urlopen(req, timeout=_READ_TIMEOUT) as resp, \
            open(dest, "wb") as fh:
        total = int(resp.headers.get("Content-Length") or 0)
        _log.debug("单线程 %s（%s）",
                   "已开始" if total else "长度未知",
                   f"{total / 1048576:.1f} MB" if total else "—")

        # 优先用 read1；Python <3.3 / 非 HTTPResponse 时回落到 read
        reader = getattr(resp, "read1", None) or resp.read

        # ★ 只有 total 已知时才发首帧；total=0 时报 0/0 会锁死为 count 模式
        if total > 0:
            ctx.progress(Progress(phase="download",
                                  bytes_done=0, bytes_total=total))

        while True:
            try:
                chunk = reader(_CHUNK)
            except socket.timeout:
                now = time.monotonic()
                if hang is None:
                    hang = now
                elif now - hang >= _HANG_TIMEOUT:
                    raise socket.timeout("长时间无数据")
                continue
            if not chunk:
                break
            hang = None
            fh.write(chunk)
            got += len(chunk)
            now = time.monotonic()
            if now - last_tick >= _TICK:
                ctx.progress(Progress(phase="download",
                                      bytes_done=got, bytes_total=total))
                last_tick = now

    # 收尾：保证最后一帧是 done==total（若 total 为 0，则显示"已下载 X"）
    ctx.progress(Progress(phase="download",
                          bytes_done=got, bytes_total=total))


def _try_multipart(url: str, dest: Path, label: str, workers: int, ctx) -> bool:
    size, supports = ctx.http.probe_range(url, timeout=15)
    if size < _MIN_PART or not supports:
        return False
    ctx.log(f"分块下载（{label}{workers} 线程，{size / 1048576:.1f} MB）")
    try:
        _multipart(url, dest, size, workers, ctx)
        return True
    except KeyboardInterrupt:
        raise
    except Exception as ex:
        ctx.log(f"分块失败（{ex}），回退单线程")
        _unlink(dest)
        return False


def _multipart(url: str, dest: Path, size: int, workers: int, ctx) -> None:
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
            from curl_cffi import requests as cr
            h = {"Range": f"bytes={s}-{e}", "User-Agent": _UA}
            r = cr.get(url, impersonate="chrome",
                       timeout=_READ_TIMEOUT, headers=h, stream=True)
            try:
                r.raise_for_status()
                total_part = e - s + 1
                got_part = 0
                with open(parts[i], "wb") as fh:
                    for piece in r.iter_content(_PART_CHUNK):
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
            finally:
                try:
                    r.close()
                except Exception:
                    pass
        except Exception as ex:
            _log.debug("分片 %d 失败: %s", i, ex, exc_info=True)
            with lock:
                errors.append(f"Part {i}: {ex}")

    threads = [threading.Thread(target=worker, args=(i, s, e), daemon=True)
               for i, (s, e) in enumerate(ranges)]
    for t in threads:
        t.start()
    stop_tick = threading.Event()

    def tick() -> None:
        while not stop_tick.is_set():
            time.sleep(_TICK)
            with lock:
                got = sum(done_bytes)
            ctx.progress(Progress(phase="download",
                                  bytes_done=got, bytes_total=size))

    # ★ 首帧：size 已知（probe_range 拿到），直接进入 bytes 模式
    ctx.progress(Progress(phase="download",
                          bytes_done=0, bytes_total=size))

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
        # 会永久留在临时目录（审计 / 评审 Issue）。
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


def _extract(tarball: Path, target: Path, content_subdir: str, ctx) -> int:
    ctx.log(f"解压 {content_subdir}/ …")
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


def _fetch_tree(repo: str, branch: str, ctx) -> list[dict]:
    q = urllib.parse.quote(branch, safe="")
    url = (f"https://api.github.com/repos/{repo}/git/trees/{q}?recursive=1")
    _log.debug("tree API %s", url)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": _UA}
    policy = ctx.retry
    attempts = policy.max_attempts()
    last: Optional[Exception] = None
    text = ""
    for i in range(1, attempts + 1):
        try:
            text = ctx.http.get_text(url, timeout=60, headers=headers)
            break
        except KeyboardInterrupt:
            raise
        except Exception as e:
            last = e
            if i < attempts:
                wait = policy.delay_for(i)
                ctx.log(f"⚠ tree API 失败（{e}），{wait:.1f}s 后重试…")
                time.sleep(wait)
    else:
        raise last if last else RuntimeError("tree API 失败")
    data = json.loads(text)
    if not isinstance(data, dict) or "tree" not in data:
        raise RuntimeError(
            f"tree API 错误：{data.get('message', text[:200])}")
    return data["tree"]


def _fetch_api(params: dict, content_subdir: str, target: Path,
               workers: int, ctx) -> int:
    archive_url = str(params.get("archive_url") or "")
    repo = str(params.get("repo") or "")
    branch = str(params.get("branch") or "")
    if not repo or not branch:
        m = _ARCHIVE_RE.match(archive_url)
        if m:
            repo = repo or m.group(1)
            branch = branch or m.group(2)
    if not repo or not branch:
        raise ValueError("strategy=api 需要 repo / branch 参数")
    ctx.log(f"查询 {repo}@{branch} 目录树 …")
    tree = _fetch_tree(repo, branch, ctx)
    prefix = content_subdir.rstrip("/") + "/"
    blobs = [(e["path"], e["path"][len(prefix):])
             for e in tree if e.get("type") == "blob"
             and e.get("path", "").startswith(prefix)]
    if not blobs:
        raise RuntimeError(f"未找到 {content_subdir}/ 内容")
    ctx.log(f"命中 {len(blobs)} 个文件")
    base = f"https://raw.githubusercontent.com/{repo}/{branch}/"
    total = len(blobs)
    lock = threading.Lock()
    done = [0]
    errors: list[str] = []
    stop = threading.Event()

    def worker() -> None:
        while True:
            with lock:
                if not blobs:
                    return
                path, rel = blobs.pop(0)
            url = base + urllib.parse.quote(path, safe="/%")
            try:
                data = ctx.http.get_bytes(url, timeout=30)
                out = target / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
            except Exception as ex:
                with lock:
                    errors.append(f"{rel}: {ex}")
                continue
            with lock:
                done[0] += 1

    threads = [threading.Thread(target=worker, daemon=True)
               for _ in range(workers)]
    stop_tick = threading.Event()

    def tick() -> None:
        while not stop_tick.is_set():
            time.sleep(_TICK)
            with lock:
                d = done[0]
            ctx.progress(Progress(phase="download", done=d, total=total))

    # 首帧（count 模式；total 明确）
    ctx.progress(Progress(phase="download", done=0, total=total))

    pt = threading.Thread(target=tick, daemon=True)
    pt.start()
    try:
        for t in threads:
            t.start()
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
    if errors and len(errors) == total:
        raise RuntimeError(f"全部失败：{errors[0]}")
    if errors:
        ctx.log(f"⚠ {len(errors)} 个失败（已忽略）")
    _log.debug(
        "_fetch_api 完成 repo=%s branch=%s dir=%s 命中=%d 成功=%d 失败=%d",
        repo, branch, content_subdir, total, done[0], len(errors))
    return done[0]


def _run_get_repo(bundle, ctx):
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
            n_md = _fetch_api(params, content_subdir, target, workers, ctx)
        else:
            tarball = tmp / "src.tar.gz"
            if not (mirror_url and _try_multipart(
                    mirror_url, tarball, "镜像，", workers, ctx)):
                if not _try_multipart(
                        archive_url, tarball, "", workers, ctx):
                    ctx.log("单线程下载…")
                    _download_single(archive_url, tarball, ctx)
            n_md = _extract(tarball, target, content_subdir, ctx)
            _unlink(tarball)
    except BaseException:
        # 含 KeyboardInterrupt：半截 tarball（可达 GB 级）与临时目录
        # 必须一并回收。
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return Bundle(data=target, meta={"kind": B.BUILTIN_DIRECTORIES,
                                     "n_md": n_md})


GET_REPO = Module(
    manifest=ModuleManifest(
        name="get-repo",
        io={B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_DIRECTORIES},
        description="下载 GitHub 仓库 content_dir/ 到临时目录",
        params_schema={
            "required": ["archive_url"],
            "properties": {
                "archive_url": {"type": "string"},
                "mirror_url":  {"type": "string"},
                "content_dir": {"type": "string"},
                "repo":        {"type": "string"},
                "branch":      {"type": "string"},
                "strategy":    {"type": "string"},
                "max_workers": {"type": "integer"},
                "retry":       {"type": "object"},
            },
        },
        supports_parallel=True,
        retry=RetryPolicy(max_times=3, delay=2.0),
    ),
    run=_run_get_repo,
)


# =========================================================================== #
# get-web
# =========================================================================== #

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>",
                       re.DOTALL | re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _html_title(html: str) -> str:
    """从 HTML 中粗提 <title>，做常见分隔符裁剪。

    例如 ``"XXX - 灰机wiki"`` → ``"XXX"``。
    """
    m = _TITLE_RE.search(html or "")
    if not m:
        return ""
    import html as _html
    t = _HTML_TAG_RE.sub("", m.group(1))
    t = t.replace("&nbsp;", " ").replace("\u00a0", " ")
    t = _html.unescape(t).strip()
    for sep in (" - ", " – ", " | ", " — ", " · "):
        if sep in t:
            t = t.split(sep)[0].strip()
            break
    return t


def _run_get_web(bundle, ctx):
    url = str(ctx.params.get("url") or "")
    if not url:
        raise ValueError("get-web 需要 params.url")
    timeout = max(5, int(ctx.params.get("timeout") or 30))
    policy = ctx.retry
    attempts = policy.max_attempts()
    last_err: Optional[Exception] = None
    html = ""
    for i in range(1, attempts + 1):
        try:
            reset = getattr(ctx.http, "reset_session", None)
            if callable(reset):
                reset()
        except Exception:
            pass
        try:
            html = ctx.http.get_text(url, timeout=timeout)
            if html:
                break
            last_err = RuntimeError("空响应")
        except KeyboardInterrupt:
            raise
        except Exception as e:
            last_err = e
        if i < attempts:
            wait = policy.delay_for(i)
            ctx.log(f"⚠ 抓取失败（{last_err}），{wait:.1f}s 后重试…")
            try:
                time.sleep(wait)
            except KeyboardInterrupt:
                raise
    else:
        raise last_err if last_err else RuntimeError("抓取失败")

    tmp = Path(tempfile.mkdtemp(prefix="lgqm_get_web_"))
    try:
        (tmp / "page.html").write_text(html, encoding="utf-8")
        meta: dict = {"url": url}
        title = _html_title(html)
        if title:
            meta["title"] = title
        (tmp / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    ctx.log(f"已抓取 {len(html)} 字节" + (f"，title={title!r}" if title else ""))
    _log.debug("get-web url=%s size=%d title=%r", url, len(html), title)
    return Bundle(data=tmp, meta={"kind": B.BUILTIN_DIRECTORIES,
                                  "n_html": 1, "url": url,
                                  "title": title})


GET_WEB = Module(
    manifest=ModuleManifest(
        name="get-web",
        io={B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_DIRECTORIES},
        description="抓取 params.url 指定的单页内容",
        params_schema={
            "required": ["url"],
            "properties": {
                "url":     {"type": "string"},
                "timeout": {"type": "integer"},
                "retry":   {"type": "object"},
            },
        },
        supports_parallel=False,
        retry=RetryPolicy(max_times=6, delay=2.0),
    ),
    run=_run_get_web,
)


# =========================================================================== #
# scrap-web
# =========================================================================== #

def _scrap_resolve_url(link: str, wiki_base: str) -> str:
    if link.startswith(("http://", "https://", "//")):
        return link
    if link.startswith("/"):
        return (wiki_base or "").rstrip("/") + link
    return urllib.parse.urljoin((wiki_base or "") + "/", link)


def _scrap_dump_meta(rec: dict) -> str:
    safe = {k: v for k, v in rec.items()
            if isinstance(v, (str, int, float))}
    return json.dumps(safe, ensure_ascii=False, indent=2)


def _run_scrap_web(bundle, ctx):
    if bundle is None or not isinstance(bundle.data, list):
        raise RuntimeError("scrap-web 需要 paths bundle（data 是 list）")
    items: list[dict] = bundle.data
    params = ctx.params
    workers = max(1, min(int(params.get("workers") or 4), 16))
    delay = max(0.0, float(params.get("delay") or 0.0))
    timeout = max(5, int(params.get("timeout") or 30))
    tmp = Path(tempfile.mkdtemp(prefix="lgqm_scrap_"))
    total = len(items)
    lock = threading.Lock()
    done = [0]
    errors: list[str] = []
    queue: list[tuple] = [(i, items[i]) for i in range(total)]

    def worker() -> None:
        while True:
            with lock:
                if not queue:
                    return
                idx, rec = queue.pop(0)
            if isinstance(rec, str):
                link, wiki_base = rec, ""
            else:
                link = str(rec.get("link") or "")
                wiki_base = str(rec.get("wiki_base") or "")
            if not link:
                with lock:
                    done[0] += 1
                continue
            url = _scrap_resolve_url(link, wiki_base)
            try:
                html = ctx.http.get_text(url, timeout=timeout)
            except Exception as ex:
                _log.debug("scrap-web 失败 url=%s err=%s", url, ex)
                with lock:
                    errors.append(f"{link}: {ex}")
                    done[0] += 1
                continue
            out_dir = tmp / f"{idx + 1:04d}"
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "page.html").write_text(html, encoding="utf-8")
            if isinstance(rec, dict):
                (out_dir / "meta.json").write_text(
                    _scrap_dump_meta(rec), encoding="utf-8")
            with lock:
                done[0] += 1
            if delay:
                time.sleep(delay)

    threads = [threading.Thread(target=worker, daemon=True)
               for _ in range(workers)]
    stop_tick = threading.Event()

    def tick() -> None:
        while not stop_tick.is_set():
            time.sleep(_TICK)
            with lock:
                d = done[0]
            ctx.progress(Progress(phase="download", done=d, total=total))

    # 首帧（count 模式；total 明确）
    ctx.progress(Progress(phase="download", done=0, total=total))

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
    if errors:
        ctx.log(f"⚠ {len(errors)} 个链接抓取失败")
    ctx.log(f"已抓取 {done[0]}/{total}")
    _log.debug("scrap-web 完成 total=%d done=%d errors=%d",
               total, done[0], len(errors))
    return Bundle(data=tmp, meta={"kind": B.BUILTIN_DIRECTORIES,
                                  "n_html": done[0], "errors": errors})


SCRAP_WEB = Module(
    manifest=ModuleManifest(
        name="scrap-web",
        io={B.BUILTIN_PATHS: B.BUILTIN_DIRECTORIES},
        description="并发抓取 links 列表，产出目录",
        params_schema={
            "properties": {
                "workers": {"type": "integer"},
                "delay":   {"type": "number"},
                "timeout": {"type": "integer"},
                "retry":   {"type": "object"},
            },
        },
        supports_parallel=True,
        retry=RetryPolicy(max_times=3, delay=2.0),
    ),
    run=_run_scrap_web,
)


__all__ = ["GET_REPO", "GET_WEB", "SCRAP_WEB"]