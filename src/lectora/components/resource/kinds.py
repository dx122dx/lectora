# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""resource 域贡献 Kind：``lectora:uri.origin`` / ``lectora:uri.runner``。"""
from __future__ import annotations

from typing import Any

from lectora.components.config import ConfigError
from lectora.components.contribution import (
    Contribution, ContributionDecl, ContributionKind, ContributionSource,
    parse_ref_declarations, source_plugin)
from lectora.utils.identifier import Identifier


def _parse_origin(raw: Any, where: str) -> list[ContributionDecl]:
    from .origin import validate_resource_name

    decls = parse_ref_declarations(raw, where)
    for decl in decls:
        try:
            validate_resource_name(decl.id, what="origin")
        except ValueError as e:
            raise ConfigError(f"{where}.{decl.id}：{e}") from e
    return decls


def _parse_runner(raw: Any, where: str) -> list[ContributionDecl]:
    from .origin import validate_resource_name

    decls = parse_ref_declarations(raw, where)
    for decl in decls:
        try:
            validate_resource_name(decl.id, what="runner")
        except ValueError as e:
            raise ConfigError(f"{where}.{decl.id}：{e}") from e
        origins = decl.extra.get("origins")
        if not isinstance(origins, list) or not origins:
            raise ConfigError(
                f"{where}.{decl.id} 必须声明非空的 origins 数组")
        for origin in origins:
            try:
                validate_resource_name(str(origin), what="origin")
            except ValueError as e:
                raise ConfigError(
                    f"{where}.{decl.id} 的 origins 非法：{e}") from e
    return decls


def _expand_origin(decl: ContributionDecl, source: ContributionSource,
                   ns: str) -> list[Contribution]:
    obj = source.import_ref(decl.ref, decl.id, "origin")
    from .origin import Origin

    if not isinstance(obj, Origin):
        raise RuntimeError(
            f"origin {decl.id}：{decl.ref} 不是 Origin 实例"
            f"（实际 {type(obj).__name__}）")
    return [Contribution(
        kind=ORIGIN_KIND.id, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name, description=decl.description, source=source_plugin(ns))]


def _expand_runner(decl: ContributionDecl, source: ContributionSource,
                   ns: str) -> list[Contribution]:
    obj = source.import_ref(decl.ref, decl.id, "runner")
    if not callable(getattr(obj, "run", None)):
        raise RuntimeError(f"runner {decl.id}：{decl.ref} 缺少 run() 方法")
    origins = [str(x).strip() for x in (decl.extra.get("origins") or [])]
    return [Contribution(
        kind=RUNNER_KIND.id, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name, description=decl.description,
        source=source_plugin(ns), extra={"origins": origins})]


ORIGIN_KIND = ContributionKind(
    id=Identifier("lectora", "uri.origin"),
    singular="origin",
    provider="ref",
    parse=_parse_origin,
    expand=_expand_origin,
    unique=True,
)

RUNNER_KIND = ContributionKind(
    id=Identifier("lectora", "uri.runner"),
    singular="runner",
    provider="ref",
    parse=_parse_runner,
    expand=_expand_runner,
    unique=True,
)

#: 启动集中登记时使用的内置 Kind 元组。
BUILTIN_KINDS = (ORIGIN_KIND, RUNNER_KIND)

__all__ = ["ORIGIN_KIND", "RUNNER_KIND", "BUILTIN_KINDS"]
