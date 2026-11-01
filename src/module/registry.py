# -*- coding: utf-8 -*-
"""统一模块注册表：内置 + 插件（命名空间由 Identifier 处理）。"""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, cast

from ..core.identifier import (BUILTIN_NAMESPACE, Identifier, IdentifierError,
                               resolve)
from ..core.registry_domain import RegistryDomain
from .module import Module

if TYPE_CHECKING:
    from ..plugin.registry import PluginRegistry


def _make_builtins(specs: dict[str, str]) -> RegistryDomain[str]:
    """内置模块表：bare → import 路径；实例化与缓存见 :func:`_load_builtin`。"""
    domain: RegistryDomain[str] = RegistryDomain("module")
    for name, ref in specs.items():
        domain.register(Identifier.builtin(name), ref)
    return domain


_BUILTIN = _make_builtins({
    # fetch
    "get-repo":           "src.builtins.fetch:GET_REPO",
    "get-web":            "src.builtins.fetch:GET_WEB",
    "scrap-web":          "src.builtins.fetch:SCRAP_WEB",
    # scan
    "scan-html":          "src.builtins.scan:SCAN_HTML",
    # transform
    "process-html":       "src.builtins.transform:PROCESS_HTML",
    "create-placeholder": "src.builtins.transform:CREATE_PLACEHOLDER",
    # sink
    "update-library":     "src.builtins.done:UPDATE_LIBRARY",
    "export-files":       "src.builtins.done:EXPORT_FILES",
    # render
    "docx-render":        "src.builtins.export:DOCX_RENDER",
    "pdf-render":         "src.builtins.export:PDF_RENDER",
    "epub-render":        "src.builtins.export:EPUB_RENDER",
    "txt-render":         "src.builtins.export:TXT_RENDER",
})

_CACHE: dict[str, Module] = {}


def get_module(name: str, *,
               registry: "PluginRegistry | None" = None) -> Module:
    try:
        ident = Identifier.parse(name)
    except ValueError as e:
        raise KeyError(str(e)) from e

    if ident.is_bare or ident.is_builtin:
        entry = _BUILTIN.get(Identifier.builtin(ident.name))
        if entry is not None:
            return _load_builtin(ident.name, cast(str, entry))
        if ident.is_builtin:
            raise KeyError(f"未知内置模块: {ident.name!r}")

    tables: dict[str, dict[str, Module]] = {}
    if registry is not None:
        for ns, table in registry.modules.items():
            tables[ns] = dict(table)

    try:
        return resolve(ident, tables)
    except IdentifierError as e:
        raise KeyError(str(e)) from e


def list_builtin() -> dict[str, str]:
    return dict(_BUILTIN.table().get(BUILTIN_NAMESPACE) or {})


def clear_cache() -> None:
    _CACHE.clear()


def _load_builtin(name: str, entry: str) -> Module:
    cached = _CACHE.get(name)
    if cached is not None:
        return cached
    mod_path, _, attr = entry.partition(":")
    mod = importlib.import_module(mod_path)
    m = getattr(mod, attr or "MODULE")
    if not isinstance(m, Module):
        raise RuntimeError(f"{entry} 不是 Module")
    if m.manifest.id != name:
        raise RuntimeError(
            f"注册名 {name!r} 与 manifest.id {m.manifest.id!r} 不一致")
    m.manifest.bind_namespace(BUILTIN_NAMESPACE)
    _CACHE[name] = m
    return m


__all__ = ["get_module", "list_builtin", "clear_cache"]