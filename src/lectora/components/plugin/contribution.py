# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一贡献登记模型：``Contribution`` + ``ContributionRegistry``。

「插件能提供什么」各由一套容器与解析分支处理会增加通道数；这里把每一件
登记项收敛成同一个记录形状 —— **三件套 + 载荷 + 来源**::

    Contribution(kind, ident, data, name, description, source)

三件套各司其职，**不许互相顶替**：``ident``（= ``ns:bare``）是唯一标识，
``name`` 是供人读取的字符串（可空 —— 空时由**展示层**回落 ``ident.name``），
``description`` 是一句话说明（**不放名称**）。

``kind`` 是类别（词汇表见本模块的 ``KIND_*`` 常量），``source`` 标注"这条是
谁加的"（:data:`SOURCE_BUILTIN` / :func:`source_plugin` / :func:`source_dynamic`），
供列表与详情显示 —— 排查「这条是谁加的」不必再去翻各插件的声明文件。
标签只有两层语义：**静态**（内置 / 插件声明）与**动态**（本地追加，可写），
与贡献 URI 的 ``static`` / ``dynamic`` 一一对应。

裸名解析**复用** ``lectora.utils.identifier.resolve``：内置优先 + 插件间唯一匹配、
同名多命名空间明确报错；命名语义全仓只有一处实现，这里不新写一套匹配。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, TypedDict

from lectora.typecheck import FreeDict
from lectora.utils.console import get_logger
from lectora.utils.identifier import Identifier, IdentifierError
from lectora.utils.identifier import resolve as resolve_ident
from lectora.utils.registry_domain import RegistryDomain

_log = get_logger("plugin.contribution")

# --------------------------------------------------------------------------- #
# 类别词汇表（唯一一份；类别表驱动解析见 plugin/kinds.py）
# --------------------------------------------------------------------------- #

KIND_MODULE = "module"
KIND_BUNDLE = "bundle"
KIND_SOURCE = "source"
KIND_FORMAT = "format"
KIND_SCRIPT = "script"
KIND_COMMAND = "command"
KIND_ORIGIN = "origin"
KIND_RUNNER = "runner"
KIND_PAGE = "page"
KIND_PANEL = "panel"

KINDS: tuple[str, ...] = (KIND_MODULE, KIND_BUNDLE, KIND_SOURCE,
                          KIND_FORMAT, KIND_SCRIPT, KIND_COMMAND,
                          KIND_ORIGIN, KIND_RUNNER, KIND_PAGE, KIND_PANEL)

#: 新增的可执行 / 界面能力不允许后写覆盖；冲突即报错。
UNIQUE_KINDS: frozenset[str] = frozenset({
    KIND_COMMAND, KIND_ORIGIN, KIND_RUNNER, KIND_PAGE, KIND_PANEL,
})

# --------------------------------------------------------------------------- #
# 来源标注（``Contribution.source`` 的取值约定）
# --------------------------------------------------------------------------- #

SOURCE_BUILTIN = "builtin"

#: 本地动态层的标签前缀 —— 与贡献 URI 的层名（``static`` / ``dynamic``）对齐：
#: 用户在 ``sources list`` / ``scripts info`` 里看到的「来源」就是这两个词。
SOURCE_DYNAMIC_PREFIX = "dynamic:"


def source_plugin(ns: str) -> str:
    """插件自带声明（静态层）。"""
    return f"plugin:{ns}"


def source_dynamic(ns: str) -> str:
    """本地动态层（用户 / 脚本追加，``data/plugins/<ns>/contributions.json``）。"""
    return f"{SOURCE_DYNAMIC_PREFIX}{ns}"


def is_dynamic(c: "Contribution") -> bool:
    """是否来自本地动态层（其余即静态层：内置 / 插件声明）。"""
    return c.source.startswith(SOURCE_DYNAMIC_PREFIX)


@dataclass(frozen=True)
class Contribution:
    """一件登记项。

    ``data`` 是类别各自的载荷（``Module`` / ``BundleManifest`` /
    ``SourceInfo`` / 格式 dict / ``PluginScript``），登记表不解释它。
    """

    kind: str
    ident: Identifier
    data: Any = None
    #: **供人读取**的名字（如「加书」「明朝败家子」）；可空，展示层回落 ``ident.name``。
    #: 数据层保持真空 —— 不把 id 冒充成 name 存进来。
    name: str = ""
    description: str = ""
    source: str = ""
    #: 声明里的附加注记（类别自解释，例如 runner 的 ``origins``）
    extra: FreeDict = field(default_factory=dict)

    @property
    def qualified_name(self) -> str:
        """总是带命名空间的 ``ns:bare``（显示 / 报错用）。"""
        return self.ident.qualified

    @property
    def display_name(self) -> str:
        """展示用名：``name`` 缺省时回落 ``ident.name``（**只在展示层发生**）。"""
        return self.name or self.ident.name


class ContributionView(TypedDict):
    """登记项的对外视图（``get://contribution/...`` 的产出）。

    三件套各有其职，**不要互相顶替**：

    - ``id``：限定名（``ns:bare``）—— 唯一标识，用来引用；
    - ``name``：**供人读取**的字符串 —— 可空（空时由消费方在**展示层**回落 id 的
      裸名部分）；**不是** id；
    - ``desc``：一句话说明 —— **不放名称**（名称去 ``name``）。
    """

    id: str
    name: str
    desc: str
    kind: str
    ns: str
    source: str
    data: Any


class ContributionWriteView(ContributionView):
    """``dynamic/new`` 的写入结果：普通视图 + 是否覆盖旧条目。"""

    #: 本次写入是否覆盖了同 id 的旧条目
    replaced: bool


class ContributionRemovedView(TypedDict):
    """``dynamic/remove`` 的删除结果。"""

    id: str
    kind: str
    ns: str
    bare: str
    removed: bool


class ContributionRegistry:
    """``kind`` → 一个 :class:`~lectora.utils.registry_domain.RegistryDomain`。

    每个类别一个域（键是 ``ns:bare``），域负责存取与快照；本类只做 kind 分派与
    三件套包装。写入只发生在加载期（命令行启动时单线程），读取遍布运行期，因此
    读侧一律返回**快照**，不把域内部容器暴露出去。
    """

    def __init__(self) -> None:
        self._domains: dict[str, RegistryDomain[Contribution]] = {}

    def domain(self, kind: str) -> RegistryDomain[Contribution]:
        """该 kind 的域（首次访问时创建）。"""
        domain = self._domains.get(kind)
        if domain is None:
            domain = RegistryDomain(kind)
            self._domains[kind] = domain
        return domain

    # ---- 写 ---- #

    def contribute(self, kind: str, ident: Identifier, data: Any, *,
                   name: str = "",
                   description: str = "",
                   source: str = "",
                   extra: Optional[FreeDict] = None) -> Contribution:
        """登记一件贡献；同 ``(kind, ns, bare)`` 后写**覆盖**先写。

        覆盖是有意的：插件按 ``priority`` 升序加载（后者覆盖前者），本地覆盖
        层又在全部插件之后合并（用户本地决定优先）。
        """
        item = Contribution(kind=kind, ident=ident, data=data, name=name,
                            description=description, source=source,
                            extra=dict(extra or {}))
        if kind in UNIQUE_KINDS and self.domain(kind).has(ident):
            raise ValueError(f"{kind} 贡献重复：{ident.qualified}")
        self.domain(kind).register(ident, item)
        _log.debug("contribute kind=%s ident=%s source=%s",
                   kind, ident.qualified, source or "-")
        return item

    # ---- 读 ---- #

    def resolve(self, kind: str, spec: "Identifier | str") -> Contribution:
        """按 ``ns:bare`` / 裸名解析（内置优先 + 插件间唯一匹配）。

        未命中抛 :class:`..utils.identifier.IdentifierError`；``spec`` 形态
        非法抛 ``ValueError``（``Identifier.parse`` 的原样行为）。
        """
        return resolve_ident(spec, self.tables(kind))

    def has(self, kind: str, spec: "Identifier | str") -> bool:
        """是否登记了该标识（形态非法 / 未命中 → ``False``）。"""
        try:
            self.resolve(kind, spec)
        except (IdentifierError, ValueError):
            return False
        return True

    def list(self, kind: str, *,
             namespace: Optional[str] = None) -> list[Contribution]:
        """该 kind 的全部贡献（可按命名空间过滤）。

        按 ``(ns, bare)`` 稳定排序 —— 插入顺序取决于插件加载顺序（
        ``priority`` 可配），不排序会让同一份配置两次运行拿到不同顺序。
        """
        return [c for ident, c in self.domain(kind).items()
                if namespace is None or ident.namespace == namespace]

    def kinds(self) -> tuple[str, ...]:
        """已登记贡献的类别（字典序）。"""
        return tuple(sorted(self._domains))

    def tables(self, kind: str) -> dict[str, dict[str, Contribution]]:
        """``{ns: {bare: Contribution}}`` 快照（交 ``Identifier.resolve`` 下钻）。"""
        return self.domain(kind).table()

    def data_tables(self, kind: str) -> dict[str, FreeDict]:
        """``{ns: {bare: data}}`` 快照（只读投影用，如模块表）。"""
        return {ns: {bare: c.data for bare, c in items.items()}
                for ns, items in self.tables(kind).items()}


__all__ = [
    "KIND_MODULE", "KIND_BUNDLE", "KIND_SOURCE", "KIND_FORMAT", "KIND_SCRIPT",
    "KIND_COMMAND", "KIND_ORIGIN", "KIND_RUNNER", "KIND_PAGE", "KIND_PANEL",
    "KINDS", "UNIQUE_KINDS", "SOURCE_BUILTIN", "SOURCE_DYNAMIC_PREFIX",
    "source_plugin", "source_dynamic", "is_dynamic",
    "Contribution", "ContributionRegistry", "ContributionView",
    "ContributionWriteView", "ContributionRemovedView",
]
