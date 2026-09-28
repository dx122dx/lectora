# -*- coding: utf-8 -*-
"""源更新：单源执行、多源并发、索引维护。"""
from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, NotRequired, Optional, TypedDict

from ..content.vfs import VFS
from ..core import types as B
from ..core.console import Progress, ProgressSink, default_sink, get_logger
from ..core.http import default_http
from ..core.retry import RetryPolicy
from ..core.types import Bundle
from ..module.context import ModuleContext
from .steps import build_steps, run_steps

if TYPE_CHECKING:
    from ..plugin.registry import PluginRegistry

_log = get_logger("pipeline.source")


class SourceSpec(TypedDict, total=False):
    """单个数据源 dict 的已知键契约（来自 sources.json 的 SourceItem）。"""
    name: str
    namespace: NotRequired[str]
    description: NotRequired[str]
    path: NotRequired[str]
    method: NotRequired[dict[str, Any]]
    pipeline: NotRequired[list]
    parallel: NotRequired[bool]
    default: NotRequired[bool]

# 每源 token 的 TTL（秒）：源更新的常规时长 + 余量；过期只是兜底，
# 正常路径由 finally 主动 revoke。
_SOURCE_TOKEN_TTL = 6 * 3600.0


def _split_qualified(source: dict[str, Any]) -> tuple[str, str]:
    """从 source dict 拆出 ``(ns, name)``。

    - 显式 ``namespace`` 字段优先；
    - 否则若 ``name`` 形如 ``"ns:name"``，拆分；
    - 否则命名空间默认 ``"builtin"``。
    """
    ns = str(source.get("namespace") or "").strip()
    name = str(source.get("name") or "").strip()
    if ns:
        return ns, name
    if ":" in name:
        left, _, right = name.partition(":")
        left, right = left.strip(), right.strip()
        if left and right:
            return left, right
    return "builtin", name


# --------------------------------------------------------------------------- #
# 单源
# --------------------------------------------------------------------------- #

def download_source(source: dict[str, Any],
                    vfs_or_dir: VFS | str | Path, *,
                    sink: Optional[ProgressSink] = None,
                    lock_dir: Optional[Path] = None,
                    registry: "PluginRegistry | None" = None,
                    ) -> tuple[int, int]:
    vfs = vfs_or_dir if isinstance(vfs_or_dir, VFS) else VFS(vfs_or_dir)
    # 已知键宽容校验（未知键放行；失败只记录、不改数据）
    from ..typecheck import check_meta
    check_meta(source, SourceSpec, where="source")
    pipeline_def = source.get("pipeline")
    if not pipeline_def:
        raise ValueError(f"源 {source.get('name')} 缺少 pipeline")
    steps = build_steps(pipeline_def, registry=registry)

    if sink is None:
        sink = default_sink(f"源 {source.get('name', '?')}")

    def _log_msg(msg: str) -> None:
        sink(Progress(phase="info", message=msg))

    _log.debug("download_source name=%s path=%s steps=%d",
               source.get("name"), source.get("path"), len(steps))

    ns, name = _split_qualified(source)

    # 每源一个 ephemeral token：能读 assets / content，能读写自己源的
    # constants.json，能把 data URI 图片落进 cache；带 TTL，执行结束
    # （finally）即吊销。由启动级 ROOT 派生（无父签发入口）。
    from ..core.app_context import AppContext
    from ..security import TokenKind, get_default_security
    sec = get_default_security()
    root = AppContext.current().root_token
    if root is None:
        raise RuntimeError("AppContext 未携带 ROOT token")
    token = sec.derive(root, [
        "get://assets/**",
        "get://content/**",
        "open://assets/cache/**",
        f"json://assets/sources/{ns}:{name}/**",
        f"open://assets/sources/{ns}:{name}/**",
    ], kind=TokenKind.EPHEMERAL, prefix=f"sources/{ns}:{name}",
        ttl=_SOURCE_TOKEN_TTL, note=f"update:{ns}:{name}")

    ctx = ModuleContext(
        vfs=vfs, http=default_http(),
        progress=sink, retry=RetryPolicy(), log=_log_msg,
        spec=dict(source), params={},
        work_dir=str(source.get("path") or "").strip("/"),
        lock_dir=lock_dir,
        source_ns=ns,
        source_name=name,
        access_token=token,
    )
    initial = Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST})
    try:
        run_steps(steps, ctx, initial=initial)
    finally:
        get_default_security().revoke(token)
        sink(Progress(phase="done", message=""))

    target = str(source.get("path") or "")
    return vfs.count(target)


# --------------------------------------------------------------------------- #
# 多源并发
# --------------------------------------------------------------------------- #

def _can_parallel(source: Any, *,
                  registry: "PluginRegistry | None" = None) -> bool:
    if source.get("parallel") is False:
        return False
    try:
        steps = build_steps(source.get("pipeline") or [], registry=registry)
    except Exception:
        return False
    return all(m.manifest.supports_parallel for m, _ in steps)


def update_sources(sources: list[dict[str, Any]],
                   content_dir_or_vfs: VFS | str | Path, *,
                   jobs: int = 2,
                   hub: Optional[Any] = None,
                   lock_dir: Optional[Path] = None,
                   registry: "PluginRegistry | None" = None,
                   ) -> dict[str, tuple[int, int, Optional[Exception]]]:
    vfs = (content_dir_or_vfs if isinstance(content_dir_or_vfs, VFS)
           else VFS(content_dir_or_vfs))
    parallel: list[dict[str, Any]] = []
    serial: list[dict[str, Any]] = []
    for s in sources:
        (parallel if _can_parallel(s, registry=registry) else serial).append(s)

    results: dict[str, tuple[int, int, Optional[Exception]]] = {}
    lock = threading.Lock()

    def _run_one(s: dict[str, Any]) -> tuple[int, int, Optional[Exception]]:
        sink = (hub.make_sink(s["name"]) if hub is not None
                else default_sink(s["name"]))
        try:
            n_dir, n_md = download_source(
                s, vfs, sink=sink,
                lock_dir=lock_dir,
                registry=registry,
            )
            return (n_dir, n_md, None)
        except Exception as e:
            _log.debug("source %s 失败: %s", s.get("name"), e, exc_info=True)
            return (0, 0, e)

    if parallel:
        n = max(1, min(int(jobs), len(parallel)))
        q: "queue.Queue[dict[str, Any]]" = queue.Queue()
        for s in parallel:
            q.put(s)

        def worker() -> None:
            while True:
                try:
                    s = q.get_nowait()
                except queue.Empty:
                    return
                res = _run_one(s)
                with lock:
                    results[s["name"]] = res

        threads = [threading.Thread(target=worker, daemon=True,
                                    name=f"lgqm-src-{i}")
                   for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            while t.is_alive():
                t.join(timeout=0.2)

    for s in serial:
        results[s["name"]] = _run_one(s)

    return results


# --------------------------------------------------------------------------- #
# 索引维护
# --------------------------------------------------------------------------- #

def write_index_if_missing(source: dict[str, Any],
                           vfs_or_dir: VFS | str | Path) -> None:
    vfs = (vfs_or_dir if isinstance(vfs_or_dir, VFS)
           else VFS(vfs_or_dir))
    rel = str(source.get("path") or "").strip("/")
    if vfs.exist(rel):
        return
    bare = str(source.get("_bare_name") or source.get("name") or "")
    desc = str(source.get("description", "") or "")
    data: dict[str, Any] = {
        "type": "volume",
        "title": desc or bare,
        "source": bare,
        "body": "",
    }
    vfs.update(rel, data, force=True)


def ensure_root_index(content_dir_or_vfs: VFS | str | Path) -> None:
    vfs = (content_dir_or_vfs if isinstance(content_dir_or_vfs, VFS)
           else VFS(content_dir_or_vfs))
    if vfs.exist(""):
        return
    vfs.update("", {
        "type": "volume",
        "title": "临高启明",
        "description": "临高启明相关公开资料与论坛旧帖",
        "body": "",
    }, force=True)


__all__ = [
    "download_source", "update_sources",
    "write_index_if_missing", "ensure_root_index",
]