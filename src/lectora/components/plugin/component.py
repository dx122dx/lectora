# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""plugin 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from lectora.components.config.component import ConfigComponent
from lectora.components.contribution.component import ContributionsComponent
from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict

from .registry import PluginRegistry
from .view import PluginView

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("plugin_view")
@marks.dependencies(ConfigComponent)
class PluginViewComponent(Component[PluginView]):
    """Session 的插件视图（``session.get[PluginViewComponent]()``）。

    只读盘发现 / 信任表；``reload()`` 丢弃缓存，下次访问重新读盘。
    """

    class Params(TypedDict, total=False):
        """``PluginViewComponent`` 的构造参数。"""

        #: ``-cplugin:<ns>:<dot.key>=<v>``：本次运行生效、不落盘
        overrides: dict[str, FreeDict]

    def __init__(self, session: "Session",
                 params: PluginViewComponent.Params,
                 *, token: object = None) -> None:
        self.session: "Session" = session
        self.value: PluginView = PluginView.from_boot(
            session.boot, session.get[ConfigComponent](),
            overrides=params.get("overrides"))

    def reload(self) -> None:
        self.value.reload()


@marks.component("plugin_registry")
@marks.dependencies(ConfigComponent, PluginViewComponent,
                    ContributionsComponent)
@marks.enable_if(
    lambda s: s.get[ConfigComponent]().snapshot.plugin.enabled)
class PluginRegistryComponent(Component[PluginRegistry]):
    """Session 的插件加载结果（``session.get[PluginRegistryComponent]()``）。

    ``plugin.enabled=false`` 时不创建：访问直接报 ``SessionError``，不再
    返回 ``None`` —— 插件关闭是「没有这个资源」，不是「资源为空」。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        from .loader import load_plugins

        self.session: "Session" = session
        self.value: PluginRegistry = load_plugins(
            session.get[PluginViewComponent](), session=session)


__all__ = ["PluginRegistryComponent", "PluginViewComponent"]
