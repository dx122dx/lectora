# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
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

from lectora.components.catalog import FormatItem, SourceInfo
from lectora.components.module import Module
from lectora.utils.identifier import Identifier
from lectora.utils.paths import has_dotdot, norm_rel
from .contribution import (KIND_FORMAT, KIND_MODULE, KIND_PAGE, KIND_PANEL,
                           KIND_SOURCE, Contribution, ContributionRegistry)
from .manifest import PluginManifest
from .ui import PageSpec

if TYPE_CHECKING:  # 仅类型：view 与 registry 互相引用的是同一个装配方
    from .view import PluginView


@dataclass
class PluginRegistry:
    """已加载插件的贡献聚合。"""

    contributions: ContributionRegistry = field(
        default_factory=ContributionRegistry)
    manifests: dict[str, PluginManifest] = field(default_factory=dict)
    status: dict[str, str] = field(default_factory=dict)
    #: 发现期冲突等未能归到单个插件 id 的问题（用于诊断，不参与加载）。
    issues: list[str] = field(default_factory=list)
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

    @property
    def pages(self) -> list[Contribution]:
        """已激活插件贡献的整页应用（带限定标识）。"""
        return self.contributions.list(KIND_PAGE)

    @property
    def panels(self) -> list[Contribution]:
        """已激活插件贡献的声明式面板（带限定标识）。"""
        return self.contributions.list(KIND_PANEL)

    def read_page_asset(self, page: "Identifier | str",
                        relpath: str = "") -> bytes:
        """读取页面声明资产目录内的文件。

        只接受已激活且受信插件的页面贡献，路径不得逃出该页面声明的 assets
        目录；``relpath`` 为空时读取入口文件。
        """
        contrib = self.contributions.resolve(KIND_PAGE, page)
        spec = contrib.data
        if not isinstance(spec, PageSpec):
            raise ValueError(f"页面 {contrib.qualified_name} 载荷类型非法")
        ns = contrib.ident.namespace
        if ns not in self.manifests or self.view is None:
            raise PermissionError(f"插件 {ns} 未激活")
        infos, _missing = self.view.find([ns])
        if not infos or not self.view.is_trusted(infos[0]):
            raise PermissionError(f"插件 {ns} 未受信")
        root = infos[0].root
        if root is None:
            raise FileNotFoundError(f"插件 {ns} 内容不可用")
        sub = relpath if relpath else spec.entry
        if (not isinstance(sub, str) or not sub
                or sub.startswith(("/", "\\")) or has_dotdot(sub)):
            raise ValueError(f"资产路径非法：{relpath!r}")
        target = norm_rel(f"{spec.assets}/{sub}")
        if target != spec.assets and not target.startswith(spec.assets + "/"):
            raise ValueError(f"资产路径越界：{relpath!r}")
        if not root.is_file(target):
            raise FileNotFoundError(relpath or spec.entry)
        return root.read_bytes(target)


__all__ = ["PluginRegistry"]
