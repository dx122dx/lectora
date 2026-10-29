# -*- coding: utf-8 -*-
"""内置终点：update-library / export-files"""
from __future__ import annotations

from pathlib import Path
from typing import TypeVar

from ..core import types as B
from ..core.console import get_logger, stage
from ..core.parallel import ParallelPolicy
from ..core.paths import is_valid_filename
from ..core.retry import RetryPolicy
from ..core.types import Bundle, BundleGroup, Chapter, ExportItem
from ..module.context import ModuleContext
from ..module.module import Module, ModuleManifest
from ..pipeline.guards import optional_bundle_or_group

_log = get_logger("builtins.done")

_DataT = TypeVar("_DataT")


def _bundles_of(bundle: Bundle[_DataT] | BundleGroup[_DataT] | None,
                err: str) -> list[Bundle[_DataT]]:
    """入参归一：单 Bundle 或 BundleGroup；None / 其它形态按各自语义报错。"""
    if isinstance(bundle, BundleGroup):
        return list(bundle.items)
    if isinstance(bundle, Bundle):
        return [bundle]
    raise RuntimeError(err)

# =========================================================================== #
# update_library
# =========================================================================== #

_MERGE_KEYS = ("title", "author", "tags")
_LOG_EVERY = 500        # 每 500 章打一条 DEBUG


def _norm_volume_rel(rel: str) -> str:
    """把历史遗留的卷 rel 归一化。"""
    if rel == "_index":
        return ""
    if rel.endswith("/_index"):
        return rel[: -len("/_index")]
    return rel


@optional_bundle_or_group(data=list, msg="update-library 需要 chapters bundle")
def _run_update_library(
    bundle: Bundle[list[Chapter]] | BundleGroup[list[Chapter]] | None,
    ctx: ModuleContext,
) -> Bundle:
    chapters: list[Chapter] = []
    for b in _bundles_of(bundle, "update-library 需要 chapters bundle"):
        chapters.extend(b.data)
    target_rel = ctx.work_dir.strip("/")
    total = len(chapters)

    _log.debug("update-library target=%r chapters=%d", target_rel, total)

    n_vol = 0
    n_ch = 0
    n_merged = 0

    with stage(ctx.progress, "写入章节", total=total,
               current=target_rel) as st:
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

            st.update(done=i, current=rel)

            if i % _LOG_EVERY == 0 and i < total:
                _log.debug("  update-library %d/%d", i, total)

    _log.debug(
        "update-library 完成 target=%r 共 %d 篇（%d 卷 / %d 章，合并字段 %d 次）",
        target_rel, total, n_vol, n_ch, n_merged,
    )

    return Bundle(meta={"kind": B.BUILTIN_DONE, "n_md": len(chapters)})


UPDATE_LIBRARY = Module(
    manifest=ModuleManifest(
        id="update-library",
        name="写入书架",
        io={B.BUILTIN_CHAPTERS: B.BUILTIN_DONE},
        description="把章节写入 VFS",
        # 整个组一起写：逐元素各调一次会把 done 变成一组，终止契约要求单 Bundle。
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_update_library,
)

# =========================================================================== #
# export_files
# =========================================================================== #

@optional_bundle_or_group(data=list, msg="export-files 需要 exportable bundle")
def _run_export_files(
    bundle: Bundle[list[ExportItem]] | BundleGroup[list[ExportItem]] | None,
    ctx: ModuleContext,
) -> Bundle:
    bundles = _bundles_of(bundle, "export-files 需要 exportable bundle")
    if ctx.out_dir is None:
        raise RuntimeError("export-files 需要 ctx.out_dir")

    out_dir = Path(ctx.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    items: list[ExportItem] = []
    for b in bundles:
        items.extend(b.data)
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
        # 产物名是唯一落盘入口：只禁危险字符（唯一口径在 core.paths）。
        # 内置 writer 有 safe_name 兜底，但插件产出的 ExportItem 没有。
        if not is_valid_filename(item.filename):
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
        id="export-files",
        name="导出落盘",
        io={B.BUILTIN_EXPORTABLE: B.BUILTIN_DONE},
        description="把 exportable 落盘到 out_dir",
        # 整个组一起落盘：产物名唯一性跨分支检查，files 汇总进单 Bundle。
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_export_files,
)

__all__ = ["UPDATE_LIBRARY", "EXPORT_FILES"]