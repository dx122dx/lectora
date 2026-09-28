# -*- coding: utf-8 -*-
"""插件注册表：按命名空间组织。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, Optional

from ..core.config import SourceInfo
from ..core.console import get_logger
from ..core.types import BundleManifest
from ..module import Module
from .manifest import PluginManifest

_log = get_logger("plugin.registry")


@dataclass
class PluginRegistry:
    """所有已加载插件贡献的内容。

    - ``modules``：``namespace → {bare_name: Module}``；
      模块的 ``manifest.namespace`` 在注册时已回填；
    - ``bundles``：``kind → BundleManifest``（可能来自任意插件）；
    - ``sources`` / ``formats``：聚合后的数据源与导出格式；
    - ``manifests`` / ``status``：诊断信息。
    """

    modules: dict[str, dict[str, Module]] = field(default_factory=dict)
    bundles: dict[str, BundleManifest] = field(default_factory=dict)
    sources: list[SourceInfo] = field(default_factory=list)
    formats: list[dict] = field(default_factory=list)
    manifests: dict[str, PluginManifest] = field(default_factory=dict)
    status: dict[str, str] = field(default_factory=dict)

    # ---- 模块 ---- #

    def add_module(self, namespace: str, name: str, module: Module) -> None:
        _log.debug("add_module ns=%s name=%s", namespace, name)
        self.modules.setdefault(namespace, {})[name] = module

    def get_module(self, namespace: str, name: str) -> Optional[Module]:
        table = self.modules.get(namespace)
        if table is None:
            return None
        return table.get(name)

    def find_by_name(self, name: str) -> list[tuple[str, Module]]:
        """在所有命名空间下查找裸名 ``name``。"""
        out: list[tuple[str, Module]] = []
        for ns, table in self.modules.items():
            m = table.get(name)
            if m is not None:
                out.append((ns, m))
        return out

    def iter_modules(self) -> Iterator[tuple[str, Module]]:
        """遍历 (``namespace:name``, Module)。"""
        for ns, table in self.modules.items():
            for name, m in table.items():
                yield f"{ns}:{name}", m

    def list_namespaces(self) -> list[str]:
        return sorted(self.modules)

    # ---- 展示 ---- #

    def module_category(self, m: Module) -> str:
        """依据 ``manifest.io`` 推断模块用途（仅供展示）。

        ``manifest.io`` 形如 ``{input_kind: output_kind}``：

        - 无 io 或 key 不可用 → ``"middle"``（未分类）
        - 有输入、无输出       → ``"sink"``
        - 其它                 → ``"middle"``

        注：旧实现在 ``input_kind is None`` 时读 ``io.get(None)``，永远拿
        不到 "source"，属于死分支；此处按语义修正。
        """
        io = m.manifest.io
        if not io:
            return "middle"
        # next(iter(io), "") 保证类型为 str（io 的键是 str）
        input_kind: str = next(iter(io), "")
        if not input_kind:
            return "middle"
        output_kind: str = io.get(input_kind, "") or ""
        if not output_kind:
            return "sink"
        return "middle"

    def is_empty(self) -> bool:
        return not (self.modules or self.sources or self.formats
                    or self.bundles)


__all__ = ["PluginRegistry"]