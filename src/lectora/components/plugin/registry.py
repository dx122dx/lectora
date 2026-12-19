# -*- coding: utf-8 -*-
"""插件注册表：统一登记表的**只读投影** + 诊断信息。

**唯一真值**是 :attr:`PluginRegistry.contributions`
（:class:`ContributionRegistry`）；``modules`` / ``sources`` / ``formats``
是它派生出的**只读投影属性**：

- 读法沿用容器形态（``registry.modules.items()`` / ``list(registry.sources)``），
  消费点不必改；
- 投影每次访问都新建容器 —— 调用方改它不会影响登记表（**写必须走**
  ``contributions.contribute``，这也是登记表能作为唯一真值的前提）。

``manifests`` / ``status`` 是**诊断**信息（不参与贡献解析，全仓只写不读；
``scripts list`` 将用 ``status`` 显示未加载插件的原因）：前者按 ns 存
manifest，后者按 ns 存加载状态串，仍是普通字典。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from lectora.core import session
from lectora.core.session import Component
from lectora.typecheck import FreeDict
from lectora.components.catalog import FormatItem, SourceInfo
from lectora.components.config.component import ConfigComponent
from lectora.components.plugin.view import PluginViewComponent
from lectora.components.module import Module
from .contribution import (KIND_FORMAT, KIND_MODULE, KIND_SOURCE,
                           ContributionRegistry)
from .manifest import PluginManifest

if TYPE_CHECKING:  # 仅类型：view 与 registry 互相引用的是同一个装配方
    from lectora.core.session import Session
    from .view import PluginView


@dataclass
class PluginRegistry:
    """已加载插件的贡献聚合。"""

    contributions: ContributionRegistry = field(
        default_factory=ContributionRegistry)
    manifests: dict[str, PluginManifest] = field(default_factory=dict)
    status: dict[str, str] = field(default_factory=dict)
    #: 本次加载所用的视图（发现结果 / 信任表）：诊断命令据此复用同一份快照
    view: Optional["PluginView"] = None

    # ------------------------------------------------------------------ #
    # 只读投影（从登记表派生；改动不影响登记表）
    # ------------------------------------------------------------------ #

    @property
    def modules(self) -> dict[str, dict[str, Module]]:
        """``namespace → {bare_name: Module}``。

        模块的 ``manifest.namespace`` 在登记时已回填（模块表要直接喂给
        ``Identifier.resolve``，因此这里保持 ``{ns: {bare: data}}`` 形状）。
        """
        return self.contributions.data_tables(KIND_MODULE)

    @property
    def sources(self) -> list[SourceInfo]:
        """聚合后的数据源（插件命名空间；``ns:bare`` 稳定排序）。"""
        return [c.data for c in self.contributions.list(KIND_SOURCE)]

    @property
    def formats(self) -> list[FormatItem]:
        """聚合后的导出格式（``name`` 已是 ``ns:bare``）。"""
        return [c.data for c in self.contributions.list(KIND_FORMAT)]


# --------------------------------------------------------------------------- #
# Session 组件
# --------------------------------------------------------------------------- #


@session.marks.component("plugin_registry")
@session.marks.dependencies(ConfigComponent, PluginViewComponent)
@session.marks.enable_if(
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
            session.get[PluginViewComponent]())


__all__ = ["PluginRegistry", "PluginRegistryComponent"]
