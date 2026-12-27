# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""catalog 域贡献 Kind：``lectora:source`` / ``lectora:format``。"""
from __future__ import annotations

from typing import Any

from lectora.components.config import ConfigError
from lectora.components.contribution import (
    Contribution, ContributionDecl, ContributionKind, ContributionSource,
    parse_file_declarations, read_json_list, source_plugin)
from lectora.typecheck import FreeDict, check_meta
from lectora.utils.identifier import Identifier


def _parse_file(raw: Any, where: str) -> list[ContributionDecl]:
    return parse_file_declarations(raw, where)


def _sources_from_items(items: list[FreeDict], ns: str,
                        source: str) -> list[Contribution]:
    from .sources import source_from_item

    out: list[Contribution] = []
    for item in items:
        info = source_from_item(item, namespace=ns)
        out.append(Contribution(
            kind=SOURCE_KIND.id, ident=Identifier(info.namespace, info.id),
            data=info, name=info.name, description=info.description,
            source=source))
    return out


def _formats_from_items(items: list[FreeDict], ns: str,
                        source: str) -> list[Contribution]:
    from .sources import format_identifier, normalize_formats

    out: list[Contribution] = []
    for fmt in normalize_formats(items, namespace=ns):
        out.append(Contribution(
            kind=FORMAT_KIND.id, ident=format_identifier(fmt), data=fmt,
            name=str(fmt.get("name") or "").strip(),
            description=str(fmt.get("description") or ""),
            source=source))
    return out


def _expand_source(decl: ContributionDecl, source: ContributionSource,
                   ns: str) -> list[Contribution]:
    items = read_json_list(source, decl.rel, what="数据源")
    return _sources_from_items(items, ns, source_plugin(ns))


def _expand_format(decl: ContributionDecl, source: ContributionSource,
                   ns: str) -> list[Contribution]:
    items = read_json_list(source, decl.rel, what="导出格式",
                           list_fields=("pipeline",))
    return _formats_from_items(items, ns, source_plugin(ns))


def _validate_source_item(item: Any, where: str) -> None:
    from .contracts import SourceItem

    if not isinstance(item, dict):
        raise ConfigError(f"{where} 必须是对象：{item!r}")
    check_meta(item, SourceItem, where=where)


def _validate_format_item(item: Any, where: str) -> None:
    from .contracts import FormatItem

    if not isinstance(item, dict):
        raise ConfigError(f"{where} 必须是对象：{item!r}")
    check_meta(item, FormatItem, where=where)


SOURCE_KIND = ContributionKind(
    id=Identifier("lectora", "source"),
    singular="数据源",
    provider="file",
    parse=_parse_file,
    expand=_expand_source,
    overlay_safe=True,
    from_items=_sources_from_items,
    validate_item=_validate_source_item,
)

FORMAT_KIND = ContributionKind(
    id=Identifier("lectora", "format"),
    singular="导出格式",
    provider="file",
    parse=_parse_file,
    expand=_expand_format,
    overlay_safe=True,
    from_items=_formats_from_items,
    validate_item=_validate_format_item,
)

#: 启动集中登记时使用的内置 Kind 元组。
BUILTIN_KINDS = (SOURCE_KIND, FORMAT_KIND)

__all__ = ["SOURCE_KIND", "FORMAT_KIND", "BUILTIN_KINDS"]
