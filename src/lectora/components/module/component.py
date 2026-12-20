# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""module 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict

from .registry import ModuleRegistry

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("modules")
class ModulesComponent(Component[ModuleRegistry]):
    """Session 的模块注册表（``session.get[ModulesComponent]()``）。

    插件贡献为空时仍可解析内置模块：``plugin_registry`` 在插件关闭时
    不存在，这里按「插件表可为空」处理而不是让它成为硬依赖。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        from lectora.components.plugin.component import PluginRegistryComponent

        self.session: "Session" = session
        # 插件未启用时只解析内置模块
        self.value: ModuleRegistry = ModuleRegistry(
            session.maybe[PluginRegistryComponent]())


__all__ = ["ModulesComponent"]
