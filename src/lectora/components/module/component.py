# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""module 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.components.contribution.component import ContributionsComponent
from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict

from .registry import ModuleRegistry

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("modules")
@marks.dependencies(ContributionsComponent)
class ModulesComponent(Component[ModuleRegistry]):
    """Session 的模块注册表（``session.get[ModulesComponent]()``）。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        self.session: "Session" = session
        from lectora.components.plugin.component import PluginRegistryComponent

        session.maybe[PluginRegistryComponent]()
        contributions = session.get[ContributionsComponent]()
        self.value: ModuleRegistry = ModuleRegistry(contributions)


__all__ = ["ModulesComponent"]
