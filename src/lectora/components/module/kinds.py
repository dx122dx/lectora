# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""模块域贡献 Kind：``lectora:pipeline.module`` / ``lectora:pipeline.bundle``。"""
from __future__ import annotations

from typing import Any

from lectora.components.contribution import (
    Contribution, ContributionDecl, ContributionKind, ContributionSource,
    parse_ref_declarations, source_plugin)
from lectora.utils.identifier import Identifier


def _parse_module(raw: Any, where: str) -> list[ContributionDecl]:
    return parse_ref_declarations(raw, where)


def _parse_bundle(raw: Any, where: str) -> list[ContributionDecl]:
    return parse_ref_declarations(raw, where)


def _expand_module(decl: ContributionDecl, source: ContributionSource,
                   ns: str) -> list[Contribution]:
    obj = source.import_ref(decl.ref, decl.id, "模块")
    from .module import Module

    if not isinstance(obj, Module):
        raise RuntimeError(
            f"模块 {decl.id}：{decl.ref} 不是 Module 实例"
            f"（实际 {type(obj).__name__}）")
    if obj.manifest.id != decl.id:
        raise RuntimeError(
            f"模块注册名 {decl.id!r} 与 ModuleManifest.id "
            f"{obj.manifest.id!r} 不一致")
    obj.manifest.namespace = ns
    return [Contribution(
        kind=MODULE_KIND.id, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name or obj.manifest.name,
        description=decl.description or obj.manifest.description,
        source=source_plugin(ns))]


def _expand_bundle(decl: ContributionDecl, source: ContributionSource,
                   ns: str) -> list[Contribution]:
    obj = source.import_ref(decl.ref, decl.id, "bundle")
    from .bundle import BundleManifest
    from .bundle import register as register_bundle

    if not isinstance(obj, BundleManifest):
        raise RuntimeError(
            f"bundle {decl.id}：{decl.ref} 不是 BundleManifest 实例"
            f"（实际 {type(obj).__name__}）")
    if obj.kind != decl.id:
        raise RuntimeError(
            f"bundle 注册名 {decl.id!r} 与 BundleManifest.kind "
            f"{obj.kind!r} 不一致")
    register_bundle(obj, namespace=ns)
    return [Contribution(
        kind=BUNDLE_KIND.id, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name, description=decl.description or obj.description,
        source=source_plugin(ns))]


def _module_view(data: Any) -> Any:
    manifest = getattr(data, "manifest", None)
    if manifest is not None:
        return manifest.view()
    from lectora.components.contribution.kind import default_to_view

    return default_to_view(data)


MODULE_KIND = ContributionKind(
    id=Identifier("lectora", "pipeline.module"),
    singular="模块",
    provider="ref",
    parse=_parse_module,
    expand=_expand_module,
    to_view=_module_view,
)

BUNDLE_KIND = ContributionKind(
    id=Identifier("lectora", "pipeline.bundle"),
    singular="bundle",
    provider="ref",
    parse=_parse_bundle,
    expand=_expand_bundle,
)

#: 启动集中登记时使用的内置 Kind 元组。
BUILTIN_KINDS = (MODULE_KIND, BUNDLE_KIND)

__all__ = ["MODULE_KIND", "BUNDLE_KIND", "BUILTIN_KINDS"]
