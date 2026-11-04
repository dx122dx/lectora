# -*- coding: utf-8 -*-
"""任务域：快照查询、产物读取、导出任务创建与取消。

**任务句柄**（``wait`` / 进度 / ``product_dir``）不在 Facade 里 —— 那是宿主
内部调度，属于 CLI 导出链的实现细节。
"""
from __future__ import annotations

from typing import IO, Any, Optional, cast

from lectora.components.resource.types import ExportTarget
from lectora.utils.json_file import JsonFile
from lectora.components.task import TaskSnapshot
from lectora.typecheck import FreeDict
from .base import Domain, path_segment


class TasksDomain(Domain):
    """任务的只读面 + 导出任务的创建 / 取消。"""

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

    def field(self, kind: str, key: str, dot: str) -> Any:
        """快照字段值（``item/<kind>/<key>$<dot>``）。"""
        return self._call(
            f"get://task/item/{path_segment(kind)}/{path_segment(key)}${dot}")

    def open_file(self, kind: str, key: str, name: str) -> IO[bytes]:
        """打开任务产物（限该任务 product 目录内的已登记产物）。"""
        return self._call(
            f"get://task/item/{path_segment(kind)}/{path_segment(key)}"
            f"/{path_segment(name)}")

    def new_export(self, fmt: str, *, targets: list[ExportTarget],
                   options: Optional[FreeDict] = None, name: str = "",
                   output: str = "") -> str:
        """创建并提交导出任务，返回任务 URI（``get://task/item/export/<key>``）。"""
        params: dict[str, object] = {"targets": list(targets)}
        if options:
            params["options"] = dict(options)
        if name:
            params["name"] = name
        if output:
            params["output"] = output
        return str(self._call(
            f"get://task/new/export/{path_segment(fmt)}", **params))

    def cancel(self, kind: str, key: str) -> TaskSnapshot:
        """请求取消（协作式），返回取消后的快照。"""
        return cast(TaskSnapshot, self._call(
            f"get://task/cancel/{path_segment(kind)}/{path_segment(key)}"))


__all__ = ["TasksDomain"]
