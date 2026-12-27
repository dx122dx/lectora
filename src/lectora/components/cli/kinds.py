# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""CLI 域贡献 Kind：``lectora:cli.command``。"""
from __future__ import annotations

import re
from typing import Any

from lectora.components.config import ConfigError
from lectora.components.contribution import (
    Contribution, ContributionDecl, ContributionKind, ContributionSource,
    parse_ref_declarations, source_plugin)
from lectora.utils.identifier import Identifier

_COMMAND_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")


def _parse_command(raw: Any, where: str) -> list[ContributionDecl]:
    decls = parse_ref_declarations(raw, where)
    for decl in decls:
        if not _COMMAND_NAME_RE.fullmatch(decl.id):
            raise ConfigError(
                f"{where} 的命令名非法：{decl.id!r}（小写字母开头，仅字母、"
                f"数字、_、-）")
        if not str(decl.extra.get("help") or "").strip():
            raise ConfigError(f"{where}.{decl.id} 缺少 help")
    return decls


def _expand_command(decl: ContributionDecl, source: ContributionSource,
                    ns: str) -> list[Contribution]:
    obj = source.import_ref(decl.ref, decl.id, "命令")
    if not isinstance(obj, type):
        raise RuntimeError(
            f"命令 {decl.id}：{decl.ref} 不是命令类（实际 {type(obj).__name__}）")
    for method in ("add_arguments", "run"):
        if not callable(getattr(obj, method, None)):
            raise RuntimeError(f"命令 {decl.id} 的处理类缺少 {method}()")
    declared_name = str(getattr(obj, "name", "") or "")
    if declared_name and declared_name != decl.id:
        raise RuntimeError(
            f"命令 {decl.id!r} 与处理类 name {declared_name!r} 不一致")
    return [Contribution(
        kind=COMMAND_KIND.id, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name, description=decl.description,
        source=source_plugin(ns))]


COMMAND_KIND = ContributionKind(
    id=Identifier("lectora", "cli.command"),
    singular="命令",
    provider="ref",
    parse=_parse_command,
    expand=_expand_command,
    unique=True,
)


__all__ = ["COMMAND_KIND"]
