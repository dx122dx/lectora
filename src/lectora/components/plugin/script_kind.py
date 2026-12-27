# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""脚本贡献 Kind：``lectora:script``。

脚本仍是插件提供的入口对象；Kind 只负责声明解析/展开与视图转换。
"""
from __future__ import annotations

import dataclasses
from typing import Any

from lectora.components.config import ConfigError
from lectora.components.contribution import (
    Contribution, ContributionDecl, ContributionKind, ContributionSource,
    parse_ref_declarations, source_plugin)
from lectora.utils.identifier import Identifier


def _parse_script(raw: Any, where: str) -> list[ContributionDecl]:
    return parse_ref_declarations(raw, where)


def _expand_script(decl: ContributionDecl, source: ContributionSource,
                   ns: str) -> list[Contribution]:
    obj = source.import_ref(decl.ref, decl.id, "脚本")
    from .script import PluginScript

    if not isinstance(obj, PluginScript):
        raise RuntimeError(
            f"脚本 {decl.id}：{decl.ref} 不是 PluginScript 实例"
            f"（实际 {type(obj).__name__}）")
    if obj.manifest.id != decl.id:
        raise RuntimeError(
            f"脚本注册名 {decl.id!r} 与 ScriptManifest.id "
            f"{obj.manifest.id!r} 不一致")

    if decl.name:
        obj.manifest.name = decl.name
    if decl.description:
        obj.manifest.description = decl.description
    usage = str(decl.extra.get("usage") or "")
    if usage:
        obj.manifest.usage = usage
    perms = decl.extra.get("uri_permissions")
    if perms is not None:
        if not isinstance(perms, list):
            raise ConfigError(
                f"scripts.{decl.id} 的 uri_permissions 必须是数组：{perms!r}")
        obj.manifest.uri_permissions = tuple(
            str(x).strip() for x in perms if str(x).strip())

    return [Contribution(
        kind=SCRIPT_KIND.id, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name or obj.manifest.name,
        description=decl.description or obj.manifest.description,
        source=source_plugin(ns))]


def _script_view(data: Any) -> Any:
    return dataclasses.asdict(data.manifest)


SCRIPT_KIND = ContributionKind(
    id=Identifier("lectora", "script"),
    singular="脚本",
    provider="ref",
    parse=_parse_script,
    expand=_expand_script,
    to_view=_script_view,
)


__all__ = ["SCRIPT_KIND"]
