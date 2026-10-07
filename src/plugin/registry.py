# -*- coding: utf-8 -*-
"""插件注册表：统一登记表的**只读投影** + 诊断信息。

改造前这里是五个平级容器（``modules`` / ``sources`` / ``formats`` /
``manifests`` / ``status``），每个类别一套形状、一套写法。现在**唯一真值**是
:attr:`PluginRegistry.contributions`（:class:`ContributionRegistry`），
``modules`` / ``sources`` / ``formats`` 降级为从登记表派生的**只读投影属性**：

- 读法保持不变（``registry.modules.items()`` / ``list(registry.sources)``），
  于是 ``module.registry.get_module``、``AppConfig.sources()`` /
  ``AppConfig.formats()`` 三处既有消费点**零改动**；
- 投影每次访问都新建容器 —— 调用方改它不会影响登记表（**写必须走**
  ``contributions.contribute``，这也是登记表能作为唯一真值的前提）。

``manifests`` / ``status`` 是**诊断**信息（不参与贡献解析，全仓只写不读；
``scripts list`` 将用 ``status`` 显示未加载插件的原因）：前者按 ns 存
manifest，后者按 ns 存加载状态串，仍是普通字典。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..core.config import SourceInfo
from ..module import Module
from .contribution import (KIND_FORMAT, KIND_MODULE, KIND_SOURCE,
                           ContributionRegistry)
from .manifest import PluginManifest


@dataclass
class PluginRegistry:
    """已加载插件的贡献聚合。"""

    contributions: ContributionRegistry = field(
        default_factory=ContributionRegistry)
    manifests: dict[str, PluginManifest] = field(default_factory=dict)
    status: dict[str, str] = field(default_factory=dict)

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
    def formats(self) -> list[dict]:
        """聚合后的导出格式（``name`` 已是 ``ns:bare``）。"""
        return [c.data for c in self.contributions.list(KIND_FORMAT)]


__all__ = ["PluginRegistry"]
