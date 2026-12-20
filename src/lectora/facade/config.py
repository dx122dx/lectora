# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""配置域：目前对外暴露的是导出格式定义（``get://config/exports``）。

其它配置域（server / tasks / log …）没有 URI 入口，属宿主内部装配，不经 Facade。
"""
from __future__ import annotations

from typing import Any

from lectora.utils.json_file import JsonFile
from lectora.typecheck import FreeDict
from .base import Domain


class ConfigDomain(Domain):
    """配置内容的只读面。"""

    def exports(self) -> JsonFile:
        """导出配置文件的 dot-accessor 视图。"""
        return self._call("get://config/exports")

    def formats(self) -> list[FreeDict]:
        """导出格式定义（``id`` 为 ``ns:bare``，含 pipeline）。"""
        return self._call("get://config/exports$formats")

    def field(self, dot: str) -> Any:
        """取导出配置的字段值（``exports$<dot>``）。"""
        return self._call(f"get://config/exports${dot}")


__all__ = ["ConfigDomain"]
