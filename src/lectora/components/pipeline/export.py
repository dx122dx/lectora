# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""导出引擎：组装 pipeline，交给统一的 run_steps。

进度（``progress: ProgressSink | None``）：
    - CLI：``RichHub.make_sink("export")``
    - WebView：``RichHub.make_sink(f"export-{tid}")``
    - 未传：``NullSink``

图片预热的进度由 **ImageCache 自己**管理（task 名 ``image-cache``），
不经过本模块。

章节组的 ``meta`` 中会携带 ``targets``，供 writer 判断"是否作为 dir 导出"，
从而决定是否输出卷标题 / 卷前言。
"""
from __future__ import annotations
from lectora.core.session import Session

import shutil
import uuid
from pathlib import Path
from typing import (TYPE_CHECKING, Any, Callable, NotRequired, Optional,
                    TypedDict)

from lectora.components.content.component import LibraryComponent
from lectora.components.content.library import ChainNode, Library
from lectora.components.config import ConfigError
from lectora.components.catalog import FormatItem
from lectora.components.catalog.component import FormatsComponent
from lectora.components.config.contracts import PipelineStepRaw
from lectora.components.module.component import ModulesComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.pipeline.component import PipelineComponent
from lectora.components.resource.component import UriRegistryComponent
from lectora.utils.console import (NullSink, Progress, ProgressSink, get_logger,
                            stage)
from lectora.utils.identifier import BUILTIN_NAMESPACE, same_identifier
from lectora.utils.http import default_http
from lectora.components.module.policy import RetryPolicy
from lectora.components.content.model import Chapter
from lectora.components.resource.types import CollectedItem, ExportTarget
from lectora.typecheck import FreeDict
from lectora.components.module import bundle as B
from lectora.components.module.bundle import Bundle, BundleGroup
from lectora.components.module.context import ModuleContext
from lectora.components.module.registry import ModuleRegistry
from .naming import (chain_label, safe_name,  # noqa: F401
                     total_items)

if TYPE_CHECKING:  # 仅类型：security / tasks 在运行期懒 import（避免循环）
    from lectora.components.security import TokenLike
    from lectora.components.task import Task

# 导出任务所需的最小权限（由创建者 token 派生）与子 token 绝对 TTL
EXPORT_PERMISSIONS = (
    "get://content/**",
    "get://assets/**",
    "url-bases://assets/**",
    "get://config/**",
)
EXPORT_TOKEN_TTL = 30 * 60.0

_log = get_logger("pipeline.export")


class PlanGroup(TypedDict):
    """``plan_groups`` 返回的分卷计划组（封闭键）。"""
    key: tuple[tuple[str | None, str | None], ...]
    chain: list[ChainNode]
    items: list[CollectedItem]
from .steps import build_steps, run_steps


def plan_groups(lib: Library, items: list[CollectedItem]) -> list[PlanGroup]:
    groups: list[PlanGroup] = []
    for it in items:
        chain = lib.dir_chain(it["path"])
        key = tuple((c["name"], c["title"]) for c in chain)
        if groups and groups[-1]["key"] == key:
            groups[-1]["items"].append(it)
        else:
            groups.append({"key": key, "chain": chain, "items": [it]})
    return groups


def _load_chapters(lib: Library, items: list[CollectedItem],
                   progress: ProgressSink,
                   cancel: Optional[Callable[[], None]] = None
                   ) -> list[Chapter]:
    out: list[Chapter] = []
    total = len(items)
    with stage(progress, "载入章节", total=total) as st:
        for i, it in enumerate(items, 1):
            if cancel is not None:
                cancel()             # 协作式取消：章节边界检查
            ch = lib.vfs.read(it["path"], load=False)
            if ch is None:
                continue
            out.append(Chapter.from_raw(ch.rel, ch.to_raw(),
                                        is_volume=ch.is_volume))
            st.update(done=i, current=it["path"])
    return out


def _merge_options(pipeline_def: list[PipelineStepRaw],
                   options: FreeDict,
                   modules: ModuleRegistry,
                   ) -> list[PipelineStepRaw]:
    """把用户 options 里的键，按模块的 user_params 白名单分发。"""
    if not options:
        return pipeline_def
    result: list[PipelineStepRaw] = []
    for item in pipeline_def:
        d: FreeDict
        if isinstance(item, str):
            try:
                mod = modules.get(item)
            except Exception:
                result.append(item)
                continue
            d = {"module": item, "params": {}}
        else:
            d = dict(item)
            mod_name = d.get("module", "")
            try:
                mod = modules.get(mod_name)
            except Exception:
                result.append(d)
                continue
        params: FreeDict = dict(d.get("params") or {})
        for k in mod.manifest.user_params:
            v = options.get(k)
            if v is not None and v != "":
                params[k] = v
        d["params"] = params
        result.append(d)
    return result


def ensure_export_files(pipeline_def: list[PipelineStepRaw]
                        ) -> list[PipelineStepRaw]:
    """保证管线最后一步是 ``export-files``（已存在则原样返回）。

    模块引用是 ``ns:bare``（裸名按内置命名空间 lectora），比较走 :func:`same_identifier`
    —— 末步已写 ``lectora:export-files`` 时不能再补一步（``link_modules``
    会因终点不再是 done 而报错）。
    """
    last = pipeline_def[-1] if pipeline_def else None
    if isinstance(last, str):
        last_name = last
    elif isinstance(last, dict):
        last_name = str(last.get("module") or "")
    else:
        last_name = ""
    if same_identifier(last_name, "lectora:export-files"):
        return pipeline_def
    return [*pipeline_def, "lectora:export-files"]


def export(lib: Library, targets: list[ExportTarget], fmt_name: str,
           options: Optional[FreeDict], out_dir: str | Path, name: str = "",
           progress: Optional[ProgressSink] = None,
           fmt_override: Optional[FormatItem] = None,
           token: Optional["TokenLike"] = None,
           cancel: Optional[Callable[[], None]] = None) -> list[Path]:
    """执行导出。``progress`` 为 None 时使用 NullSink（无进度）。

    ``token``：**本次导出使用的调用者身份**（``TokenLike | None``；由创建
    任务的一方派生/传入），导出线程按它解析资源；``fmt_override``：已应用
    过 ``--override`` 的格式 dict；None 时按 ``fmt_name`` 正常查找。
    """
    env = Session.current()
    if fmt_override is not None:
        fmt = fmt_override
    else:
        fmt = env.get[FormatsComponent]().find(fmt_name)
        if fmt is None:
            raise ConfigError(
                f"未知导出格式: {fmt_name}（请检查 data/exports.json）")

    pipeline_def = list(fmt.get("pipeline") or [])
    if not pipeline_def:
        raise ConfigError(f"格式 {fmt_name} 未定义 pipeline")

    modules = env.get[ModulesComponent]()
    pipeline_def = ensure_export_files(pipeline_def)

    # 装配只做一次并复用同一份结果：每次 build_steps 都会解析模块（可能
    # import 插件模块）并整链 link_modules 校验。失败仍发生在昂贵操作之前。
    pipeline_def = _merge_options(pipeline_def, options or {}, modules)
    steps = build_steps(pipeline_def, modules=modules)

    sink: ProgressSink = progress or NullSink()
    sink(Progress(phase="info", message=f"展开目标：{fmt_name}"))

    if cancel is not None:
        cancel()
    items = lib.collect(targets)
    if not items:
        raise ValueError("所选目标不含任何章节")
    chapters = _load_chapters(lib, items, sink, cancel)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = safe_name(name) if name else safe_name(
        env.get[PipelineComponent]().auto_name(targets, items))

    ctx = ModuleContext(
        vfs=lib.vfs, http=default_http(),
        registry=env.get[UriRegistryComponent](),
        progress=sink, retry=RetryPolicy(),
        log=get_logger("pipeline.export"),
        params={}, work_dir="",
        lock_dir=env.get[PathsComponent]().lock_dir,
        out_dir=out_dir, out_name=fname,
        source_ns=BUILTIN_NAMESPACE,
        source_name="export",
        access_token=token,
    )

    initial = BundleGroup(
        items=[Bundle(data=ch, meta={"kind": B.BUILTIN_CHAPTER})
               for ch in chapters],
        meta={"kind": B.BUILTIN_CHAPTER, "targets": list(targets)},
    )
    final = run_steps(steps, ctx, initial=initial, cancel=cancel)

    files = [Path(p) for p in final.meta.get("files", [])]

    sink(Progress(phase="done",
                  message=f"已导出 {len(files)} 个文件"))
    return files


def export_task(task: "Task", lib: Library, targets: list[ExportTarget],
                fmt_name: str, options: Optional[FreeDict], name: str = "",
                token: Optional["TokenLike"] = None,
                fmt_override: Optional[FormatItem] = None) -> list[Path]:
    """任务版导出：staging → product，并把产物登记到 task。

    staging 在 ``tasks/temp/export/<id>``；成功后逐个搬到
    ``tasks/product/export/<id>``（同盘 move）。失败/取消时 temp 由
    :class:`lectora.components.task.model.Task` 统一清理，不留半成品。
    """
    staging = task.temp_dir("out")
    files = export(lib, targets, fmt_name, options, staging, name=name,
                   progress=task.sink, fmt_override=fmt_override,
                   token=token, cancel=task.check_cancel)
    product = task.product_dir()
    moved: list[Path] = []
    for src in files:
        dest = product / src.name
        if dest.exists():
            dest.unlink()
        shutil.move(str(src), dest)
        task.add_file(dest.name, dest)
        moved.append(dest)
    return moved


def submit_export_task(*, token: Optional["TokenLike"],
                       targets: list[ExportTarget], fmt_name: str,
                       options: Optional[FreeDict] = None, name: str = "",
                       key: Optional[str] = None, web: bool = False,
                       title: str = "", copy_to: str = "",
                       fmt_override: Optional[FormatItem] = None) -> "Task":
    """创建并提交导出任务（CLI 与网页统一入口）。

    ``key`` 缺省自动生成；``copy_to`` 仅由服务端宿主传入（完成后从 product
    复制一份到该位置，失败只记警告不影响产物）。
    """
    from lectora.components.task.component import TaskComponent

    env = Session.current()
    mgr = env.get[TaskComponent]()
    task = mgr.create("export", key or uuid.uuid4().hex[:12],
                      title=title or f"导出 {fmt_name}",
                      token=token, render=True, web=web)
    child = task.derive_token(list(EXPORT_PERMISSIONS),
                              ttl=EXPORT_TOKEN_TTL)

    def _run(t: "Task") -> None:
        export_task(t, env.get[LibraryComponent](), targets, fmt_name,
                    options, name=name, token=child, fmt_override=fmt_override)
        if copy_to:
            try:
                t.copy_out(copy_to)
            except Exception as e:  # noqa: BLE001 —— 复制失败不影响产物
                _log.warning("导出产物复制失败 %s: %s", copy_to, e)

    mgr.submit(task, _run)
    return task


__all__ = [
    "export", "export_task", "submit_export_task", "plan_groups",
    "ensure_export_files", "safe_name", "chain_label", "total_items",
    "EXPORT_PERMISSIONS", "EXPORT_TOKEN_TTL",
]