# -*- coding: utf-8 -*-
"""导出引擎：组装 pipeline，交给统一的 run_steps。

进度（``progress: ProgressSink | None``）：
    - CLI：``RichHub.make_sink("export")``
    - WebView：``RichHub.make_sink(f"export-{tid}")``
    - 未传：``NullSink``

图片预热的进度由 **ImageCache 自己**管理（task 名 ``image-cache``），
不经过本模块。

bundle.meta 中会携带 ``targets``，供 writer 判断"是否作为 dir 导出"，
从而决定是否输出卷标题 / 卷前言。
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, NotRequired, Optional, TypedDict

from ..content.library import Library
from ..core import types as B
from ..core.config import ConfigError
from ..core.console import NullSink, Progress, ProgressSink
from ..core.identifier import same_identifier
from ..core.http import default_http
from ..core.retry import RetryPolicy
from ..core.types import Bundle, Chapter
from ..module.context import ModuleContext
from ..module.registry import get_module
from .naming import (auto_name, chain_label, safe_name,  # noqa: F401
                     total_items)

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from ..security import TokenLike


class PlanGroup(TypedDict, total=False):
    """``plan_groups`` 返回的分卷计划组（封闭键）。"""
    key: tuple
    chain: list[Any]
    items: list[Any]
from .steps import build_steps, run_steps


def plan_groups(lib: Library, items: list[dict]) -> list[dict]:
    groups: list[dict] = []
    for it in items:
        chain = lib.dir_chain(it["path"])
        key = tuple((c.get("name"), c.get("title")) for c in chain)
        if groups and groups[-1]["key"] == key:
            groups[-1]["items"].append(it)
        else:
            groups.append({"key": key, "chain": chain, "items": [it]})
    return groups


def _load_chapters(lib: Library, items: list[dict],
                   progress: ProgressSink) -> list[Chapter]:
    out: list[Chapter] = []
    total = len(items)
    progress(Progress(phase="load", done=0, total=total))
    for i, it in enumerate(items, 1):
        ch = lib.vfs.read(it["path"], load=False)
        if ch is None:
            continue
        out.append(Chapter.from_raw(ch.rel, ch.to_raw(),
                                    is_volume=ch.is_volume))
        progress(Progress(phase="load", done=i, total=total,
                          current=it["path"]))
    progress(Progress(phase="load", done=total, total=total))
    return out


def _merge_options(pipeline_def: list, options: dict, registry) -> list:
    """把用户 options 里的键，按模块的 user_params 白名单分发。"""
    if not options:
        return pipeline_def
    result = []
    for item in pipeline_def:
        if isinstance(item, str):
            try:
                mod = get_module(item, registry=registry)
            except Exception:
                result.append(item)
                continue
            d = {"module": item, "params": {}}
        else:
            d = dict(item)
            mod_name = d.get("module", "")
            try:
                mod = get_module(mod_name, registry=registry)
            except Exception:
                result.append(d)
                continue
        params = dict(d.get("params") or {})
        for k in mod.manifest.user_params:
            v = options.get(k)
            if v is not None and v != "":
                params[k] = v
        d["params"] = params
        result.append(d)
    return result


def ensure_export_files(pipeline_def: list) -> list:
    """保证管线最后一步是 ``export-files``（已存在则原样返回）。

    模块引用是 ``ns:bare``（裸名按 builtin），比较走 :func:`same_identifier`
    —— 末步已写 ``builtin:export-files`` 时不能再补一步（``link_modules``
    会因终点不再是 done 而报错）。
    """
    last = pipeline_def[-1] if pipeline_def else None
    if isinstance(last, str):
        last_name = last
    elif isinstance(last, dict):
        last_name = str(last.get("module") or "")
    else:
        last_name = ""
    if same_identifier(last_name, "builtin:export-files"):
        return pipeline_def
    return [*pipeline_def, "builtin:export-files"]


def export(lib: Library, targets: list[dict], fmt_name: str,
           options: Optional[dict], out_dir: str | Path, name: str = "",
           progress: Optional[ProgressSink] = None,
           fmt_override: Optional[dict] = None,
           token: Optional["TokenLike"] = None) -> list[Path]:
    """执行导出。``progress`` 为 None 时使用 NullSink（无进度）。

    ``token``：**本次导出使用的调用者身份**（``TokenLike | None``；由创建
    任务的一方派生/传入），导出线程按它解析资源；``fmt_override``：已应用
    过 ``--override`` 的格式 dict；None 时按 ``fmt_name`` 正常查找。
    """
    if fmt_override is not None:
        fmt = fmt_override
    else:
        fmt = lib.config.find_format(fmt_name)
        if fmt is None:
            raise ConfigError(
                f"未知导出格式: {fmt_name}（请检查 data/exports.json）")

    pipeline_def = list(fmt.get("pipeline") or [])
    if not pipeline_def:
        raise ConfigError(f"格式 {fmt_name} 未定义 pipeline")

    registry = getattr(lib.config, "plugin_registry", None)
    pipeline_def = ensure_export_files(pipeline_def)

    # Issue 9：旧实现在这里装配一次（结果丢弃），run_steps 时又装配一次；
    # 每次都会 get_module（可能 import 插件模块）并整链 link_modules 校验。
    # 现在只装配一次，并复用同一份结果 —— 失败时机不变（仍在昂贵操作之前）。
    pipeline_def = _merge_options(pipeline_def, options or {}, registry)
    steps = build_steps(pipeline_def, registry=registry)

    sink: ProgressSink = progress or NullSink()
    sink(Progress(phase="info", message=f"展开目标：{fmt_name}"))

    items = lib.collect(targets)
    if not items:
        raise ValueError("所选目标不含任何章节")
    chapters = _load_chapters(lib, items, sink)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = safe_name(name) if name else safe_name(
        auto_name(lib, targets, items))

    ctx = ModuleContext(
        vfs=lib.vfs, http=default_http(),
        progress=sink, retry=RetryPolicy(),
        log=lambda m: sink(Progress(phase="info", message=m)),
        spec={}, params={}, work_dir="",
        lock_dir=lib.config.lock_dir,
        out_dir=out_dir, out_name=fname,
        source_ns="builtin",
        source_name="export",
        access_token=token,
    )

    initial = Bundle(
        data=chapters,
        meta={"kind": B.BUILTIN_CHAPTERS, "targets": list(targets)},
    )
    final = run_steps(steps, ctx, initial=initial)

    files: list[Path] = []
    if final is not None and final.meta:
        for p in final.meta.get("files", []):
            files.append(Path(p))

    sink(Progress(phase="done",
                  message=f"已导出 {len(files)} 个文件"))
    return files


__all__ = [
    "export", "plan_groups", "ensure_export_files",
    "safe_name", "auto_name", "chain_label", "total_items",
]