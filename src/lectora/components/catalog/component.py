# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""catalog 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.components.config.component import ConfigComponent
from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict

from .views import FormatCatalog, SourceCatalog

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("sources")
@marks.dependencies(ConfigComponent)
class SourcesComponent(Component[SourceCatalog]):
    """数据源视图（``session.get[SourcesComponent]()``）：本地配置 + 插件贡献。

    ``maybe_component[PluginRegistryComponent]()`` 不判 ``plugin.enabled``：
    那是 ``plugin`` 域的知识，本层只关心「拿不拿得到」。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        from lectora.components.plugin.component import PluginRegistryComponent

        self.session: "Session" = session
        self.value: SourceCatalog = SourceCatalog(
            session.get[ConfigComponent](),
            session.maybe[PluginRegistryComponent]())

    def reload(self) -> None:
        """丢弃缓存（下次访问重新读文件）。"""
        self.value.reset()


@marks.component("formats")
@marks.dependencies(ConfigComponent)
class FormatsComponent(Component[FormatCatalog]):
    """导出格式视图（``session.get[FormatsComponent]()``）：文件 + 插件贡献。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        from lectora.components.plugin.component import PluginRegistryComponent

        self.session: "Session" = session
        self.value: FormatCatalog = FormatCatalog(
            session.get[ConfigComponent](),
            session.maybe[PluginRegistryComponent]())

    def reload(self) -> None:
        """丢弃缓存（下次访问重新读文件）。"""
        self.value.reset()


__all__ = ["SourcesComponent", "FormatsComponent"]
