# -*- coding: utf-8 -*-
"""模块注册表：内置模块 + 插件提供的模块（命名空间由 Identifier 处理）。

实例化而非模块级全局：内置模块的绑定状态（``manifest.bind_namespace``）属于
**进程内的一次性装配**，放在实例里才能随环境（Session 资源）一起被替换与收尾，
也不会让测试之间共享隐式状态。
"""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Optional

from lectora.core import session
from lectora.core.session import Component
from lectora.typecheck import FreeDict
from lectora.utils.identifier import (BUILTIN_NAMESPACE, Identifier, IdentifierError,
                               resolve)
from .module import Module

if TYPE_CHECKING:  # 仅类型：module 层不依赖 plugin 层的实现
    from lectora.core.session import Session
    from lectora.components.plugin.registry import PluginRegistry

_BUILTIN: dict[str, str] = {
    # fetch
    "get-repo":           "lectora.components.module.builtins.fetch:GET_REPO",
    "get-web":            "lectora.components.module.builtins.fetch:GET_WEB",
    "scrap-web":          "lectora.components.module.builtins.fetch:SCRAP_WEB",
    # scan
    "scan-html":          "lectora.components.module.builtins.scan:SCAN_HTML",
    # transform
    "process-html":       "lectora.components.module.builtins.transform:PROCESS_HTML",
    "create-placeholder": "lectora.components.module.builtins.transform:CREATE_PLACEHOLDER",
    # sink
    "update-library":     "lectora.components.module.builtins.done:UPDATE_LIBRARY",
    "export-files":       "lectora.components.module.builtins.done:EXPORT_FILES",
    # render
    "docx-render":        "lectora.components.module.builtins.export:DOCX_RENDER",
    "pdf-render":         "lectora.components.module.builtins.export:PDF_RENDER",
    "epub-render":        "lectora.components.module.builtins.export:EPUB_RENDER",
    "txt-render":         "lectora.components.module.builtins.export:TXT_RENDER",
}


class ModuleRegistry:
    """把模块名解析成 :class:`Module`（内置优先，插件按命名空间）。

    ``plugins`` 是已加载插件的注册表；为 ``None`` 时只能解析内置模块。
    """

    def __init__(self, plugins: Optional["PluginRegistry"] = None) -> None:
        self.plugins: Optional["PluginRegistry"] = plugins
        self._builtin: dict[str, Module] = {}

    # ---- 解析 ---- #

    def get(self, name: str) -> Module:
        """解析模块名；不认识 → ``KeyError``。"""
        try:
            ident = Identifier.parse(name)
        except ValueError as e:
            raise KeyError(str(e)) from e

        if ident.is_bare or ident.is_builtin:
            entry = _BUILTIN.get(ident.name)
            if entry is not None:
                return self._load_builtin(ident.name, entry)
            if ident.is_builtin:
                raise KeyError(f"未知内置模块: {ident.name!r}")

        tables: dict[str, dict[str, Module]] = {}
        if self.plugins is not None:
            for ns, table in self.plugins.modules.items():
                tables[ns] = dict(table)

        try:
            return resolve(ident, tables)
        except IdentifierError as e:
            raise KeyError(str(e)) from e

    def list_builtin(self) -> dict[str, str]:
        """内置模块表（``裸名 → import 路径``）。"""
        return dict(_BUILTIN)

    def clear(self) -> None:
        """丢弃内置缓存（下次访问重新 import）。"""
        self._builtin.clear()

    # ---- 内置模块 ---- #

    def _load_builtin(self, name: str, entry: str) -> Module:
        cached = self._builtin.get(name)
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
        self._builtin[name] = m
        return m


# --------------------------------------------------------------------------- #
# Session 组件
# --------------------------------------------------------------------------- #


@session.marks.component("modules")
class ModulesComponent(Component[ModuleRegistry]):
    """Session 的模块注册表（``session.get[ModulesComponent]()``）。

    插件贡献为空时仍可解析内置模块：``plugin_registry`` 在插件关闭时
    不存在，这里按「插件表可为空」处理而不是让它成为硬依赖。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        from lectora.components.plugin.registry import PluginRegistryComponent

        self.session: "Session" = session
        # 插件未启用时只解析内置模块
        self.value: ModuleRegistry = ModuleRegistry(
            session.maybe[PluginRegistryComponent]())


__all__ = ["ModuleRegistry", "ModulesComponent"]
