# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""任务创建类型：表单描述与创建入口的抽象 + 注册表。

类型只描述自己的字段并负责参数校验 / 创建 / 提交；生命周期仍归
:class:`lectora.components.task.manager.TaskManager`。内置类型在首次查询时
惰性导入，避免 ``task`` 包与 ``pipeline`` 包循环依赖。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, NotRequired, Optional, Required, TypedDict

from lectora.typecheck import FreeDict

if TYPE_CHECKING:
    from lectora.components.security import TokenLike
    from .model import Task


class TaskTypeError(ValueError):
    """任务类型校验 / 创建失败（origin 层按 ``code`` 翻成 ``ResourceError``）。

    ``code`` 使用语义码字符串（与 ``resource.types`` 的错误码常量同值），
    ``task`` 包本身不反向依赖 ``resource`` 包。
    """

    def __init__(self, message: str, *, code: str = "malformed") -> None:
        super().__init__(message)
        self.code: str = code


class TaskFieldOption(TypedDict):
    """下拉 / 多选字段的一个选项。"""

    value: str
    label: str
    group: NotRequired[str]   # 可选分组名（同一字段内按分组展示）


class TaskFieldView(TypedDict, total=False):
    """新建任务表单的一个字段（前端按 ``kind`` 通用渲染）。"""

    key: Required[str]
    label: Required[str]
    kind: Required[str]       # text/number/boolean/select/suggest/multiselect/
                              # text_list/content_targets
    required: bool
    default: Any
    options: list[TaskFieldOption]
    min: float
    max: float
    step: float
    description: str
    placeholder: str
    refresh: bool      # 该字段变化后前端重新请求 schema


class TaskTypeView(TypedDict):
    """类型选择框的一项。"""

    id: str
    label: str
    description: str


class TaskTypeSchema(TypedDict):
    """某个创建类型的完整表单描述。"""

    id: str
    label: str
    description: str
    fields: list[TaskFieldView]


class TaskRef(TypedDict):
    """创建结果中的任务引用。"""

    kind: str
    key: str
    id: str
    title: str


class TaskCreated(TypedDict, total=False):
    """创建任务的返回体。"""

    type: Required[str]
    tasks: Required[list[TaskRef]]
    message: str


class TaskType(ABC):
    """任务创建类型：展示元数据 + 表单 schema + 创建实现。"""

    id: str = ""
    label: str = ""
    description: str = ""

    def view(self) -> TaskTypeView:
        """类型选择框用的摘要视图。"""
        return {"id": self.id, "label": self.label or self.id,
                "description": self.description}

    @abstractmethod
    def schema(self, params: FreeDict, *,
               token: Optional["TokenLike"]) -> TaskTypeSchema:
        """按当前表单值计算字段列表（动态选项 / 格式参数随值变化）。"""

    @abstractmethod
    def create(self, params: FreeDict, *, token: Optional["TokenLike"],
               copy_to: str = "") -> TaskCreated:
        """校验参数、创建并提交任务，返回创建出的任务引用。"""


_REGISTRY: dict[str, TaskType] = {}
_LOADED = False


def register_task_type(task_type: TaskType) -> None:
    """登记一个任务创建类型（同 id 覆盖）。"""
    tid = str(getattr(task_type, "id", "") or "").strip()
    if not tid:
        raise ValueError("任务类型缺少 id")
    _REGISTRY[tid] = task_type


def _ensure_loaded() -> None:
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    try:
        from lectora.components.pipeline import task_types as _builtins  # noqa: F401
    except Exception as e:  # noqa: BLE001 —— 注册表不可用时给出明确失败
        _LOADED = False
        raise TaskTypeError(
            f"内置任务类型加载失败：{type(e).__name__}: {e}",
            code="internal") from e


def list_task_types() -> list[TaskTypeView]:
    """全部已登记类型（按 id 排序）。"""
    _ensure_loaded()
    return [task_type.view() for _, task_type in sorted(_REGISTRY.items())]


def get_task_type(type_id: str) -> TaskType:
    """按类型 id 取实现；未知 / 空 → ``TaskTypeError``（not_found）。"""
    _ensure_loaded()
    tid = str(type_id or "").strip()
    task_type = _REGISTRY.get(tid)
    if task_type is None:
        raise TaskTypeError(f"未知任务类型：{tid or '(空)'}",
                            code="not_found")
    return task_type


def task_ref(task: "Task") -> TaskRef:
    """任务 → 创建结果里的引用。"""
    return {"kind": task.kind, "key": task.key, "id": task.id,
            "title": task.title}


__all__ = [
    "TaskType", "TaskTypeError", "TaskFieldOption", "TaskFieldView",
    "TaskTypeView", "TaskTypeSchema", "TaskRef", "TaskCreated",
    "register_task_type", "list_task_types", "get_task_type", "task_ref",
]
