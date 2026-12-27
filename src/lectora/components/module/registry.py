# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""模块注册表：内置模块 + 插件提供的模块（统一由贡献登记表解析）。

内置模块作为 ``lectora`` 命名空间的静态贡献记录存在；登记表首次访问时惰性
import 并填充，失败单条记 warning 跳过。
"""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Optional

from lectora.utils.console import get_logger
from lectora.utils.identifier import (BUILTIN_NAMESPACE, Identifier,
                                      IdentifierError)
from .module import Module

if TYPE_CHECKING:  # 仅类型：运行期不依赖贡献域实现细节
    from lectora.components.contribution.registry import Contributions

_log = get_logger("module.registry")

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


def load_builtin_modules() -> list[tuple[str, Module]]:
    """惰性 import 内置模块并绑定 ``lectora`` 命名空间；坏条目 warning 跳过。"""
    out: list[tuple[str, Module]] = []
    for name, entry in _BUILTIN.items():
        mod_path, _, attr = entry.partition(":")
        try:
            mod = importlib.import_module(mod_path)
            obj = getattr(mod, attr or "MODULE")
            if not isinstance(obj, Module):
                raise RuntimeError(f"{entry} 不是 Module")
            if obj.manifest.id != name:
                raise RuntimeError(
                    f"注册名 {name!r} 与 manifest.id {obj.manifest.id!r} 不一致")
            obj.manifest.bind_namespace(BUILTIN_NAMESPACE)
        except Exception as e:  # noqa: BLE001 —— 单条失败不毁整表
            _log.warning("内置模块 %s 加载失败，已跳过：%s", name, e)
            continue
        out.append((name, obj))
    return out


class ModuleRegistry:
    """把模块名解析成 :class:`Module`（内置与插件都在贡献登记表中）。"""

    def __init__(self, contributions: Optional["Contributions"] = None) -> None:
        if contributions is None:
            from lectora.components.contribution.builtins import \
                register_builtin_kinds
            from lectora.components.contribution.registry import Contributions

            contributions = Contributions()
            register_builtin_kinds(contributions)
        self.contributions: "Contributions" = contributions

    def get(self, name: str) -> Module:
        """解析模块名；不认识 → ``KeyError``。"""
        from .kinds import MODULE_KIND

        try:
            ident = Identifier.parse(name)
        except ValueError as e:
            raise KeyError(str(e)) from e
        try:
            contribution = self.contributions.resolve(MODULE_KIND.id, ident)
        except (IdentifierError, ValueError) as e:
            raise KeyError(str(e)) from e
        data = contribution.data
        if not isinstance(data, Module):
            raise KeyError(f"模块 {name!r} 的载荷不是 Module")
        return data

    def list_builtin(self) -> dict[str, str]:
        """内置模块表（``裸名 → import 路径``）。"""
        return dict(_BUILTIN)


__all__ = ["ModuleRegistry", "load_builtin_modules"]
