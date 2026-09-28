# -*- coding: utf-8 -*-
"""插件注册表：按命名空间组织。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..core.config import SourceInfo
from ..core.console import get_logger
from ..module import Module
from .manifest import PluginManifest

_log = get_logger("plugin.registry")


@dataclass
class PluginRegistry:
    """所有已加载插件贡献的内容。

    - ``modules``：``namespace → {bare_name: Module}``；
      模块的 ``manifest.namespace`` 在注册时已回填；
    - ``sources`` / ``formats``：聚合后的数据源与导出格式；
    - ``manifests`` / ``status``：诊断信息。
    """

    modules: dict[str, dict[str, Module]] = field(default_factory=dict)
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


__all__ = ["PluginRegistry"]
