# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件层声明适配：把 ``provides`` 交给已注册 Kind 解析/展开。

Kind 契约与规则不在本模块；这里只提供插件根的中立来源实现与加载期循环。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from lectora.components.config import ConfigError
from lectora.components.contribution import (
    Contribution, ContributionDecl, ContributionSource)
from lectora.components.contribution.registry import Contributions
from lectora.utils.identifier import Identifier, IdentifierError

if TYPE_CHECKING:
    from .root import PluginRoot


class PluginContributionSource:
    """``PluginRoot`` → ``ContributionSource`` 中立协议适配。"""

    def __init__(self, root: "PluginRoot") -> None:
        self.root: "PluginRoot" = root

    def import_ref(self, ref: str, label: str, what: str) -> Any:
        dotted, _, attr = ref.partition(":")
        attr = attr or "MODULE"
        try:
            mod = self.root.import_module(dotted)
        except Exception as e:
            raise RuntimeError(
                f"{what} {label}：import {dotted!r} 失败：{e}") from e
        try:
            return getattr(mod, attr)
        except AttributeError as e:
            raise RuntimeError(
                f"{what} {label}：{ref} 中未找到属性 {attr}") from e

    def read_text(self, rel: str) -> str:
        return self.root.read_text(rel)


def _available(contributions: Contributions) -> str:
    return "、".join(k.qualified for k in contributions.kind_ids())


def expand_provides(provides: Any, *, contributions: Contributions,
                    source: ContributionSource, ns: str,
                    where: str = "provides") -> list[Contribution]:
    """按已注册 Kind 校验并展开一个插件的 ``provides`` 块。"""
    if provides is None:
        return []
    if not isinstance(provides, dict):
        raise ConfigError(f"{where} 必须是对象（类别 → 声明）：{provides!r}")
    out: list[Contribution] = []
    for key, raw in provides.items():
        key_text = str(key)
        try:
            kind = contributions.resolve_kind(key_text)
        except (IdentifierError, ValueError) as e:
            raise ConfigError(
                f"{where} 里有未知类别 {key_text!r}"
                f"（可用：{_available(contributions)}）") from e
        decls = kind.parse(raw, f"{where}.{key_text}")
        for decl in decls:
            out.extend(kind.expand(decl, source, ns))
    return out


def summarize(provides: Any, *,
              contributions: Optional[Contributions] = None
              ) -> list[tuple[str, list[str]]]:
    """原始 ``provides`` → ``[(人读类别名, [标识 / 相对路径, ...]), ...]``。"""
    if not isinstance(provides, dict):
        return []
    out: dict[str, list[str]] = {}
    for key, value in provides.items():
        key_text = str(key)
        label = key_text
        if contributions is not None:
            try:
                label = contributions.resolve_kind(key_text).singular
            except (IdentifierError, ValueError):
                label = key_text
        if isinstance(value, dict):
            items = [str(k) for k in value]
        elif isinstance(value, list):
            items = [str(x) for x in value]
        else:
            items = [str(value)]
        out.setdefault(label, []).extend(items)
    return list(out.items())


def raw_declarations_of(provides: Any, contributions: Contributions,
                        kind: "Identifier | str", *,
                        strict: bool = False
                        ) -> list[ContributionDecl]:
    """诊断 / 命令发现用：只解析指定 Kind 的声明（不 import 插件代码）。"""
    if not isinstance(provides, dict):
        return []
    try:
        wanted = contributions.resolve_kind(kind).id
    except (IdentifierError, ValueError):
        return []
    out: list[ContributionDecl] = []
    for key, raw in provides.items():
        key_text = str(key)
        try:
            kind_def = contributions.resolve_kind(key_text)
        except (IdentifierError, ValueError):
            if strict:
                raise ConfigError(
                    f"provides 里有未知类别 {key_text!r}"
                    f"（可用：{_available(contributions)}）")
            continue
        if kind_def.id != wanted:
            continue
        try:
            out.extend(kind_def.parse(raw, f"provides.{key_text}"))
        except ConfigError:
            if strict:
                raise
    return out


__all__ = [
    "PluginContributionSource", "expand_provides", "summarize",
    "raw_declarations_of",
]
