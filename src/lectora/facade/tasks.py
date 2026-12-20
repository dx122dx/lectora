# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""任务域：类型列表 / 表单 / 创建、快照查询、产物读取、取消与删除。

**任务句柄**（``wait`` / 进度 / ``product_dir``）不在 Facade 里 —— 那是宿主
内部调度，属于 CLI 与后台编排的实现细节。
"""
from __future__ import annotations

from typing import IO, Optional, cast

from lectora.components.task import (TaskCreated, TaskSnapshot, TaskTypeSchema,
                                     TaskTypeView)
from lectora.typecheck import FreeDict
from lectora.utils.json_file import JsonFile
from .base import Domain, path_segment


class TasksDomain(Domain):
    """任务的公开 API：创建类型驱动的建任务 + 只读查询 + 取消 / 删除。"""

    def list(self, *, kind: str = "",
             state: str = "") -> list[TaskSnapshot]:
        """任务快照列表（按启动时间倒序）。"""
        return self._call("get://task/list", kind=kind, state=state)

    def get(self, kind: str, key: str) -> TaskSnapshot:
        """单个任务的快照。"""
        data = self._call(
            f"get://task/item/{path_segment(kind)}/{path_segment(key)}")
        return cast(TaskSnapshot,
                    data.data if isinstance(data, JsonFile) else data)

    def field(self, kind: str, key: str, dot: str) -> object:
        """快照字段值（``item/<kind>/<key>$<dot>``）。"""
        return self._call(
            f"get://task/item/{path_segment(kind)}/{path_segment(key)}${dot}")

    def open_file(self, kind: str, key: str, name: str) -> IO[bytes]:
        """打开任务产物（限该任务 product 目录内的已登记产物）。"""
        return self._call(
            f"get://task/item/{path_segment(kind)}/{path_segment(key)}"
            f"/{path_segment(name)}")

    def types(self) -> list[TaskTypeView]:
        """可用的任务创建类型列表。"""
        return cast(list[TaskTypeView], self._call("get://task/types"))

    def schema(self, type_id: str, *,
               params: Optional[FreeDict] = None) -> TaskTypeSchema:
        """某类型的表单描述（按当前表单值计算动态字段）。"""
        return cast(TaskTypeSchema, self._call(
            f"get://task/type/{path_segment(type_id)}/schema",
            params=dict(params or {})))

    def create(self, type_id: str, *,
               params: Optional[FreeDict] = None,
               copy_to: str = "") -> TaskCreated:
        """按类型创建并提交任务，返回创建出的任务引用。"""
        call_params: dict[str, object] = {"params": dict(params or {})}
        if copy_to:
            call_params["copy_to"] = copy_to
        return cast(TaskCreated, self._call(
            f"get://task/create/{path_segment(type_id)}", **call_params))

    def cancel(self, kind: str, key: str) -> TaskSnapshot:
        """请求取消（协作式），返回取消后的快照。"""
        return cast(TaskSnapshot, self._call(
            f"get://task/cancel/{path_segment(kind)}/{path_segment(key)}"))

    def delete(self, kind: str, key: str) -> bool:
        """删除任务（运行中先协作式取消，收尾后清理记录与产物）。"""
        return bool(self._call(
            f"get://task/delete/{path_segment(kind)}/{path_segment(key)}"))


__all__ = ["TasksDomain"]
