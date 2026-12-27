# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一贡献登记模型：``Contribution`` / 视图 / 来源标注。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TypedDict

from lectora.typecheck import FreeDict
from lectora.utils.identifier import BUILTIN_NAMESPACE, Identifier

#: 内置静态层标签 —— 与内置命名空间同值。
SOURCE_BUILTIN = BUILTIN_NAMESPACE

#: 本地动态层的标签前缀 —— 与贡献 URI 的层名（``static`` / ``dynamic``）对齐。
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

    ``kind`` 是已注册 Kind 的规范标识；``data`` 是类别各自的载荷，登记表不解释它。
    """

    kind: Identifier
    ident: Identifier
    data: Any = None
    #: **供人读取**的名字；可空，展示层回落 ``ident.name``。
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
        """展示用名：``name`` 缺省时回落 ``ident.name``（只在展示层发生）。"""
        return self.name or self.ident.name


class ContributionView(TypedDict):
    """登记项的对外视图：``id`` / ``name`` / ``desc`` 三件套各有其职。"""

    id: str
    name: str
    desc: str
    kind: str
    ns: str
    source: str
    data: Any


class ContributionWriteView(ContributionView):
    """``dynamic/new`` 的写入结果：普通视图 + 是否覆盖旧条目。"""

    replaced: bool


class ContributionRemovedView(TypedDict):
    """``dynamic/remove`` 的删除结果。"""

    id: str
    kind: str
    ns: str
    bare: str
    removed: bool


@dataclass(frozen=True)
class ContributionDecl:
    """一条**声明**（还没变成贡献）。

    - 引用型：``id`` 是声明键（bare），``ref`` 是 ``"pkg.mod:ATTR"``；
    - 文件型：``rel`` 是相对插件根的文件路径。
    """

    id: str = ""
    name: str = ""
    ref: str = ""
    rel: str = ""
    description: str = ""
    extra: FreeDict = field(default_factory=dict)

    @property
    def label(self) -> str:
        """显示用标识：引用型给 bare 名，文件型给相对路径。"""
        return self.id or self.rel


__all__ = [
    "SOURCE_BUILTIN", "SOURCE_DYNAMIC_PREFIX",
    "source_plugin", "source_dynamic", "is_dynamic",
    "Contribution", "ContributionView", "ContributionWriteView",
    "ContributionRemovedView", "ContributionDecl",
]
