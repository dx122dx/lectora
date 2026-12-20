# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""登记项域：模块 / 源 / 格式 / 脚本 / bundle 的读与动态层写。

三层视图：``all``（静态 + 动态合并） / ``static``（内置 + 插件声明，只读） /
``dynamic``（本地追加层，可增删）。写侧另有两道约束：数据型类别白名单在 origin
判定，脚本 token 的命名空间在签发期钉死；这里只拼 URI。
"""
from __future__ import annotations

import json
from typing import Any

from lectora.components.plugin.contribution import (
    ContributionRemovedView, ContributionView, ContributionWriteView)
from lectora.components.resource.types import ERROR_CODE_MALFORMED
from lectora.typecheck import FreeDict
from .base import Domain, path_segment
from .errors import FacadeError

_LAYERS = ("all", "static", "dynamic")


class ContributionsDomain(Domain):
    """登记项管理面。"""

    def _layer(self, layer: str) -> str:
        low = str(layer or "all").strip().lower()
        if low not in _LAYERS:
            raise FacadeError.local(
                ERROR_CODE_MALFORMED,
                f"未知层 {layer!r}（可用：{' / '.join(_LAYERS)}）")
        return low

    def _path(self, layer: str, verb: str, *segs: str) -> str:
        uri = f"get://contribution/{layer}/{verb}"
        for s in segs:
            if s:
                uri += f"/{path_segment(s)}"
        return uri

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #

    def list(self, *, layer: str = "all", kind: str = "",
             ns: str = "") -> list[ContributionView]:
        """列登记项（``kind`` / ``ns`` 可选过滤）。"""
        layer = self._layer(layer)
        if ns and not kind:
            raise FacadeError.local(
                ERROR_CODE_MALFORMED, "按命名空间过滤必须同时给 kind")
        return self._call(self._path(layer, "list", kind, ns))

    def info(self, kind: str, ns: str, bare: str, *,
             layer: str = "all") -> ContributionView:
        """单条登记项视图（模块的 ``data`` 即 ``ModuleView``）。"""
        return self._call(
            self._path(self._layer(layer), "info", kind, ns, bare))

    def field(self, kind: str, ns: str, bare: str, dot: str, *,
              layer: str = "all") -> Any:
        """下钻单条登记项的载荷字段（``$<dot>``）。"""
        return self._call(
            self._path(self._layer(layer), "info", kind, ns, bare) + f"${dot}")

    # ------------------------------------------------------------------ #
    # 写（只在动态层）
    # ------------------------------------------------------------------ #

    def add(self, kind: str, ns: str, bare: str, data: FreeDict, *,
            name: str = "", description: str = "") -> ContributionWriteView:
        """写入 / 同名覆盖一条数据型登记项（返回视图，含 ``replaced``）。"""
        params: dict[str, str] = {
            "data": json.dumps(data, ensure_ascii=False)}
        if name:
            params["name"] = name
        if description:
            params["description"] = description
        return self._call(
            self._path("dynamic", "new", kind, ns, bare), **params)

    def remove(self, kind: str, ns: str, bare: str) -> ContributionRemovedView:
        """删除一条动态登记项（静态层不可删）。"""
        return self._call(self._path("dynamic", "remove", kind, ns, bare))


__all__ = ["ContributionsDomain"]
