# -*- coding: utf-8 -*-
"""内置终点：update-library / export-files"""
from __future__ import annotations

import time
from pathlib import Path

from ..core import types as B
from ..core.console import Progress, get_logger
from ..core.retry import RetryPolicy
from ..core.types import Bundle, Chapter, ExportItem
from ..module.module import Module, ModuleManifest

_log = get_logger("builtins.done")

# =========================================================================== #
# update_library
# =========================================================================== #

_MERGE_KEYS = ("title", "author", "tags")
_TICK_SEC = 0.05        # 进度上报最小间隔
_LOG_EVERY = 500        # 每 500 章打一条 DEBUG


def _norm_volume_rel(rel: str) -> str:
    """把历史遗留的卷 rel 归一化。"""
    if rel == "_index":
        return ""
    if rel.endswith("/_index"):
        return rel[: -len("/_index")]
    return rel


def _run_update_library(bundle, ctx):
    if bundle is None or not isinstance(bundle.data, list):
        raise RuntimeError("update-library 需要 chapters bundle")
    chapters: list[Chapter] = bundle.data
    target_rel = ctx.work_dir.strip("/")
    total = len(chapters)

    _log.debug("update-library target=%r chapters=%d", target_rel, total)

    ctx.progress(Progress(phase="write", done=0, total=total,
                          current=target_rel))

    n_vol = 0
    n_ch = 0
    n_merged = 0
    last_tick = time.monotonic()

    for i, ch in enumerate(chapters, 1):
        ch.parse()
        rel = ch.rel
        if ch.is_volume:
            rel = _norm_volume_rel(rel)
        if target_rel:
            rel = f"{target_rel}/{rel}".strip("/") if rel else target_rel

        if ch.is_volume and rel == target_rel and target_rel:
            old = ctx.vfs.read(target_rel, load=False)
            if old is not None and not old.is_volume:
                for k in _MERGE_KEYS:
                    if k in ch.meta:
                        continue
                    v = old.meta.get(k)
                    if v in (None, "", []):
                        continue
                    ch.meta[k] = v
                    n_merged += 1

        ctx.vfs.update(rel, ch, force=True)

        if ch.is_volume:
            n_vol += 1
        else:
            n_ch += 1

        now = time.monotonic()
        if i == total or (now - last_tick) >= _TICK_SEC:
            ctx.progress(Progress(phase="write", done=i, total=total,
                                  current=rel))
            last_tick = now

        if i % _LOG_EVERY == 0 and i < total:
            _log.debug("  update-library %d/%d", i, total)

    ctx.progress(Progress(phase="write", done=total, total=total))

    _log.debug(
        "update-library 完成 target=%r 共 %d 篇（%d 卷 / %d 章，合并字段 %d 次）",
        target_rel, total, n_vol, n_ch, n_merged,
    )

    return Bundle(meta={"kind": B.BUILTIN_DONE, "n_md": len(chapters)})


UPDATE_LIBRARY = Module(
    manifest=ModuleManifest(
        name="update-library",
        io={B.BUILTIN_CHAPTERS: B.BUILTIN_DONE},
        description="把章节写入 VFS",
        supports_parallel=True,
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_update_library,
)

# =========================================================================== #
# export_files
# =========================================================================== #

def _run_export_files(bundle, ctx):
    if bundle is None or not isinstance(bundle.data, list):
        raise RuntimeError("export-files 需要 exportable bundle")
    if ctx.out_dir is None:
        raise RuntimeError("export-files 需要 ctx.out_dir")

    out_dir = Path(ctx.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    items = bundle.data
    total = len(items)

    # 不在这里报 phase="write" —— writer 内部会报 phase="render"。
    # export-files 只做落盘（文件系统操作，通常 < 1ms），无需单独进度。
    written: dict[str, Path] = {}
    for item in items:
        if not isinstance(item, ExportItem):
            raise RuntimeError(
                f"export-files 收到非法 item: {type(item).__name__}")
        if item.filename in written:
            raise RuntimeError(
                f"export-files 收到重复文件名: {item.filename}")
        # 产物名是唯一落盘入口：只禁危险字符（与 webview._FILE 同口径）。
        # 内置 writer 有 safe_name 兜底，但插件产出的 ExportItem 没有。
        if (not item.filename
                or any(c in item.filename for c in '/\\:*?"<>|')
                or any(ord(c) < 32 for c in item.filename)):
            raise RuntimeError(
                f"export-files 非法文件名: {item.filename!r}")
        target = out_dir / item.filename
        _log.debug("export-files 写盘 %s", target)
        item.write(target)
        written[item.filename] = target

    _log.debug("export-files 完成 out_dir=%s files=%d",
               out_dir, len(written))

    return Bundle(meta={"kind": B.BUILTIN_DONE,
                        "files": [str(p) for p in written.values()]})


EXPORT_FILES = Module(
    manifest=ModuleManifest(
        name="export-files",
        io={B.BUILTIN_EXPORTABLE: B.BUILTIN_DONE},
        description="把 exportable 落盘到 out_dir",
        supports_parallel=True,
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_export_files,
)

__all__ = ["UPDATE_LIBRARY", "EXPORT_FILES"]