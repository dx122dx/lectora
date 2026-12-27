# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""catalog 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.components.config.component import ConfigComponent
from lectora.components.contribution.component import ContributionsComponent
from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict

from .views import FormatCatalog, SourceCatalog

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("sources")
@marks.dependencies(ConfigComponent, ContributionsComponent)
class SourcesComponent(Component[SourceCatalog]):
    """数据源视图（``session.get[SourcesComponent]()``）：本地配置 + 贡献记录。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        self.session: "Session" = session
        from lectora.components.plugin.component import PluginRegistryComponent

        session.maybe[PluginRegistryComponent]()
        self.value: SourceCatalog = SourceCatalog(
            session.get[ConfigComponent](),
            session.get[ContributionsComponent]())

    def reload(self) -> None:
        """丢弃缓存（下次访问重新读文件）。"""
        self.value.reset()


@marks.component("formats")
@marks.dependencies(ConfigComponent, ContributionsComponent)
class FormatsComponent(Component[FormatCatalog]):
    """导出格式视图（``session.get[FormatsComponent]()``）：文件 + 贡献记录。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        self.session: "Session" = session
        from lectora.components.plugin.component import PluginRegistryComponent

        session.maybe[PluginRegistryComponent]()
        self.value: FormatCatalog = FormatCatalog(
            session.get[ConfigComponent](),
            session.get[ContributionsComponent]())

    def reload(self) -> None:
        """丢弃缓存（下次访问重新读文件）。"""
        self.value.reset()


__all__ = ["SourcesComponent", "FormatsComponent"]
