# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置任务创建类型：导出与数据源更新。

表单字段只描述能力（后端 schema），前端按通用控件渲染；创建入口复用既有导出
与源更新编排，不复制业务规则。
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Iterable, Optional

from lectora.components.catalog import find_format
from lectora.components.catalog.format_view import FormatField, FormatView, _formats_view
from lectora.components.catalog.component import FormatsComponent, SourcesComponent
from lectora.components.config import ConfigError
from lectora.components.content.component import LibraryComponent
from lectora.components.module.component import ModulesComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.pipeline.export import submit_export_task
from lectora.components.pipeline.source_update import (SourceSetupError,
                                                        apply_override_rules,
                                                        parse_source_rules,
                                                        select_sources,
                                                        source_specs,
                                                        start_update)
from lectora.components.pipeline.component import PipelineComponent
from lectora.components.task.types import (TaskCreated, TaskFieldOption,
                                           TaskFieldView, TaskType,
                                           TaskTypeError, TaskTypeSchema,
                                           register_task_type, task_ref)
from lectora.core.session import Session
from lectora.typecheck import FreeDict
from lectora.utils.paths import has_dotdot, is_valid_rel_path

if TYPE_CHECKING:
    from lectora.components.catalog.contracts import FormatItem
    from lectora.components.catalog import SourceInfo
    from lectora.components.resource.types import ExportTarget
    from lectora.components.security import TokenLike

#: 导出模块参数键 → 中文标签（展示用；未知键回落 key 本身）。
_EXPORT_LABELS: dict[str, str] = {
    "font": "字体",
    "size_pt": "字号(pt)",
    "line_height": "行距",
    "page_size": "页面",
    "margin_top_cm": "上边距(cm)",
    "margin_bottom_cm": "下边距(cm)",
    "margin_left_cm": "左边距(cm)",
    "margin_right_cm": "右边距(cm)",
    "encoding": "编码",
    "header": "页眉",
    "page_numbers": "页码",
    "warm_images": "预加载图片",
}


def _str_list(raw: Any, key: str) -> list[str]:
    """可选字符串列表参数：缺失 / None → 空；类型不对 → malformed。"""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        raise TaskTypeError(f"{key} 必须是字符串数组")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise TaskTypeError(f"{key} 的每一项必须是字符串")
        text = item.strip()
        if text:
            out.append(text)
    return out


def _bool_param(raw: Any, key: str, *, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise TaskTypeError(f"{key} 必须是布尔值")


def _int_param(raw: Any, key: str, *, default: int, minimum: int = 1) -> int:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise TaskTypeError(f"{key} 必须是整数")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise TaskTypeError(f"{key} 必须是整数") from None
    if value < minimum:
        raise TaskTypeError(f"{key} 不能小于 {minimum}")
    return value


def _format_options(formats: Iterable["FormatItem"]
                    ) -> list[TaskFieldOption]:
    out: list[TaskFieldOption] = []
    for f in formats:
        fid = str(f.get("id") or "")
        if not fid:
            continue
        name = str(f.get("name") or "").strip()
        label = f"{name} ({fid})" if name else fid
        out.append({"value": fid, "label": label})
    return out


def _field_kind(field: FormatField) -> str:
    ftype = str(field.get("type") or "string")
    if ftype == "boolean":
        return "boolean"
    if "enum" in field:
        return "select"
    if "examples" in field:
        return "suggest"
    if ftype in ("integer", "number"):
        return "number"
    return "text"


def _option_list(values: Any) -> list[TaskFieldOption]:
    out: list[TaskFieldOption] = []
    if not isinstance(values, list):
        return out
    seen: set[str] = set()
    for v in values:
        if v is None:
            continue
        text = str(v)
        if not text or text in seen:
            continue
        seen.add(text)
        out.append({"value": text, "label": text})
    return out


def _export_field(field: FormatField, view: FormatView) -> TaskFieldView:
    key = str(field.get("key") or "")
    kind = _field_kind(field)
    defaults = view.get("defaults") or {}
    raw_default = (defaults[key] if key in defaults
                   else field.get("default"))
    out: TaskFieldView = {
        "key": key,
        "label": _EXPORT_LABELS.get(key, key),
        "kind": kind,
        "required": False,
    }
    desc = str(field.get("description") or "")
    if desc:
        out["description"] = desc
    if kind == "boolean":
        out["default"] = True if raw_default is None else bool(raw_default)
        return out
    if kind == "select":
        options = _option_list(field.get("enum"))
        if options:
            out["options"] = options
        if raw_default is None:
            default = options[0]["value"] if options else ""
        else:
            default = str(raw_default)
        out["default"] = default
        return out
    if kind == "suggest":
        options = _option_list(field.get("examples"))
        if options:
            out["options"] = options
        out["default"] = "" if raw_default is None else str(raw_default)
        if key == "font":
            out["placeholder"] = "字体族名或 .ttf/.ttc 路径"
        return out
    if kind == "number":
        if raw_default is not None:
            out["default"] = raw_default
        if field.get("type") == "integer":
            out["step"] = 1
        return out
    out["default"] = "" if raw_default is None else str(raw_default)
    return out


def _unknown_format(name: str) -> TaskTypeError:
    return TaskTypeError(f"未知导出格式：{name}", code="not_found")


class ExportTaskType(TaskType):
    """导出任务：目标 + 格式及其模块参数，提交到 ``export_task``。"""

    id = "export"
    label = "导出"
    description = "把选定内容导出为指定格式文件"

    @staticmethod
    def _load_formats(token: Optional["TokenLike"]
                      ) -> tuple[list["FormatItem"], "FormatItem"]:
        env = Session.current()
        try:
            formats = env.get[FormatsComponent]().require()
        except ConfigError as e:
            raise TaskTypeError(f"导出格式配置错误：{e}") from e
        if not formats:
            raise TaskTypeError("没有可用的导出格式", code="not_found")
        return list(formats), formats[0]

    def schema(self, params: FreeDict, *,
               token: Optional["TokenLike"]) -> TaskTypeSchema:
        raw_formats, first = self._load_formats(token)
        options = _format_options(raw_formats)
        raw_name = str(params.get("format") or "").strip()
        if raw_name:
            fmt = find_format(raw_formats, raw_name)
            if fmt is None:
                raise _unknown_format(raw_name)
        else:
            fmt = first
        fmt_name = str(fmt.get("id") or "")
        view = _formats_view([fmt], token)[0]
        fields: list[TaskFieldView] = [
            {"key": "targets", "label": "导出目标", "kind": "content_targets",
             "required": True,
             "description": "选择目录或章节（目录会展开为其中全部章节）"},
            {"key": "format", "label": "格式", "kind": "select",
             "required": True, "options": options, "default": fmt_name,
             "refresh": True},
        ]
        for item in view.get("fields") or []:
            fields.append(_export_field(item, view))
        fields.append({
            "key": "name", "label": "册名", "kind": "text", "default": "",
            "placeholder": "可选，默认卷名",
        })
        return {"id": self.id, "label": self.label,
                "description": self.description, "fields": fields}

    def create(self, params: FreeDict, *, token: Optional["TokenLike"],
               copy_to: str = "") -> TaskCreated:
        raw_targets = params.get("targets")
        if not isinstance(raw_targets, list) or not raw_targets:
            raise TaskTypeError("请先选择要导出的内容")
        targets: list["ExportTarget"] = []
        for item in raw_targets:
            if not isinstance(item, dict):
                raise TaskTypeError("导出目标格式错误")
            path = str(item.get("path") or "").strip("/")
            kind = str(item.get("kind") or "md")
            if kind not in ("dir", "md"):
                raise TaskTypeError(f"未知导出目标类型：{kind}")
            if path:
                if has_dotdot(path) or not is_valid_rel_path(path):
                    raise TaskTypeError(f"导出目标路径不合法：{path}")
            elif kind != "dir":
                raise TaskTypeError("根目录只能作为目录目标")
            targets.append({"path": path, "kind": kind})

        fmt_name = str(params.get("format") or "").strip()
        if not fmt_name:
            raise TaskTypeError("未指定导出格式")
        raw_formats, _first = self._load_formats(token)
        fmt = find_format(raw_formats, fmt_name)
        if fmt is None:
            raise _unknown_format(fmt_name)
        resolved_name = str(fmt.get("id") or "")
        view = _formats_view([fmt], token)[0]

        options: FreeDict = {}
        for field in view.get("fields") or []:
            key = str(field.get("key") or "")
            if not key or key not in params:
                continue
            raw_value = params[key]
            kind = _field_kind(field)
            if kind == "boolean":
                options[key] = _bool_param(raw_value, key)
                continue
            if kind == "number":
                if raw_value is None or raw_value == "":
                    continue
                if isinstance(raw_value, bool):
                    raise TaskTypeError(f"{key} 必须是数字")
                try:
                    value = float(raw_value)
                except (TypeError, ValueError):
                    raise TaskTypeError(f"{key} 必须是数字") from None
                if math.isnan(value) or math.isinf(value):
                    raise TaskTypeError(f"{key} 必须是有限数字")
                options[key] = int(value) if value.is_integer() else value
                continue
            if raw_value is None:
                continue
            if isinstance(raw_value, (dict, list)):
                raise TaskTypeError(f"{key} 必须是字符串")
            text = str(raw_value).strip()
            if not text:
                continue
            enum = field.get("enum")
            if kind == "select" and isinstance(enum, list):
                allowed = [str(v) for v in enum if v is not None]
                if allowed and text not in allowed:
                    raise TaskTypeError(
                        f"{key} 取值不在允许范围：{text}")
            options[key] = text

        name = str(params.get("name") or "").strip()
        task = submit_export_task(
            token=token, targets=targets, fmt_name=resolved_name,
            options=options, name=name, web=True, copy_to=copy_to)
        return {"type": self.id, "tasks": [task_ref(task)],
                "message": f"已创建导出任务：{resolved_name}"}


class UpdateTaskType(TaskType):
    """数据源更新任务：筛选与更新编排全部复用 CLI 同一套实现。"""

    id = "update"
    label = "数据源更新"
    description = "按现有 CLI 规则更新配置的数据源（会触网 / 写盘）"

    @staticmethod
    def _sources() -> list["SourceInfo"]:
        env = Session.current()
        catalog = env.get[SourcesComponent]()
        err = catalog.error()
        if err is not None:
            raise TaskTypeError(f"数据源配置错误：{err}")
        return catalog.sources()

    def schema(self, params: FreeDict, *,
               token: Optional["TokenLike"]) -> TaskTypeSchema:
        sources = self._sources()
        tag_names = sorted({str(tag.qualified)
                            for s in sources for tag in s.tags})
        options: list[TaskFieldOption] = []
        for tag in tag_names:
            options.append({"value": "tag:" + tag,
                            "label": "标签 · " + tag,
                            "group": "按标签"})
        for s in sources:
            label = f"{s.name} ({s.qualified_name})" if s.name \
                else s.qualified_name
            options.append({"value": "source:" + s.qualified_name,
                            "label": label,
                            "group": "按数据源"})
        fields: list[TaskFieldView] = [
            {"key": "selection", "label": "更新目标", "kind": "multiselect",
             "options": options,
             "description": "数据源与标签在同一处多选；不选时按默认组 + "
                            "仅到期规则更新，同时选择时取交集；多选标签表示且"},
            {"key": "out_of_date", "label": "仅更新到期的源",
             "kind": "boolean", "default": False,
             "description": "按 update_policy 与锁记录判定"},
            {"key": "force", "label": "忽略连续失败上限",
             "kind": "boolean", "default": False},
            {"key": "jobs", "label": "并行度", "kind": "number",
             "default": 2, "min": 1, "step": 1},
            {"key": "override", "label": "临时覆盖", "kind": "text_list",
             "default": [],
             "description": "每条等价命令行 --override 规则（默认类别 source）"},
        ]
        return {"id": self.id, "label": self.label,
                "description": self.description, "fields": fields}

    def create(self, params: FreeDict, *, token: Optional["TokenLike"],
               copy_to: str = "") -> TaskCreated:
        selected = _str_list(params.get("selection"), "selection")
        names: list[str] = []
        tags: list[str] = []
        for item in selected:
            if item.startswith("source:"):
                name = item[len("source:"):].strip()
                if name:
                    names.append(name)
            elif item.startswith("tag:"):
                tag = item[len("tag:"):].strip()
                if tag:
                    tags.append(tag)
            else:
                raise TaskTypeError(f"未知更新目标：{item}")
        out_of_date = _bool_param(params.get("out_of_date"), "out_of_date")
        force = _bool_param(params.get("force"), "force")
        jobs = _int_param(params.get("jobs"), "jobs", default=2, minimum=1)
        override_raw = _str_list(params.get("override"), "override")
        try:
            rules = parse_source_rules(override_raw)
        except ValueError as e:
            raise TaskTypeError(str(e)) from e

        try:
            sel = select_sources(names=names, tags=tags or None,
                                 out_of_date=out_of_date, force=force,
                                 update=True)
        except SourceSetupError as e:
            raise TaskTypeError(e.message) from e
        if sel.missing:
            parts: list[str] = []
            for name, reason in sel.missing:
                if reason and not reason.startswith("未找到"):
                    parts.append(f"{name}（{reason}）")
                else:
                    parts.append(name)
            raise TaskTypeError(
                "未找到数据源：" + "、".join(parts), code="not_found")

        todo = sel.targets
        if rules:
            env = Session.current()
            todo = apply_override_rules(
                todo, sel.all_sources, rules,
                warn=env.get[PipelineComponent]().warn)
        specs = source_specs(todo)
        if not specs:
            skipped: list[str] = []
            if sel.blocked:
                skipped.append(f"连续失败达上限 {len(sel.blocked)} 个")
            if sel.stale:
                skipped.append(f"未到期 {len(sel.stale)} 个")
            msg = "没有需要更新的源"
            if skipped:
                msg += "（跳过：" + "，".join(skipped) + "）"
            return {"type": self.id, "tasks": [], "message": msg}

        env = Session.current()
        run = start_update(
            specs,
            vfs=env.get[LibraryComponent]().vfs,
            jobs=jobs,
            lock_dir=env.get[PathsComponent]().lock_dir,
            modules=env.get[ModulesComponent](),
            parent_token=token,
            background=True)
        refs = [task_ref(t) for t in run.tasks]
        skipped_parts: list[str] = []
        if sel.blocked:
            skipped_parts.append(f"连续失败达上限 {len(sel.blocked)} 个")
        if sel.stale:
            skipped_parts.append(f"未到期 {len(sel.stale)} 个")
        msg = f"已创建 {len(refs)} 个源更新任务"
        if skipped_parts:
            msg += "（跳过：" + "，".join(skipped_parts) + "）"
        return {"type": self.id, "tasks": refs, "message": msg}


register_task_type(ExportTaskType())
register_task_type(UpdateTaskType())

__all__ = ["ExportTaskType", "UpdateTaskType"]
