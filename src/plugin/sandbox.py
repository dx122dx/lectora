# -*- coding: utf-8 -*-
"""给插件装上沙箱：配置 + 声明 → :class:`PluginModuleLoader`。

开关只有用户能关（``plugin.sandbox.enabled``）；插件只能通过
``plugin.json`` 的 ``sandbox.allow`` 往名单里**加**模块，加的是什么都写在
信任确认里。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..sandbox.loader import PluginModuleLoader

if TYPE_CHECKING:
    from ..core.config import AppConfig
    from .manifest import PluginManifest
    from .root import PluginRoot


def configure_sandbox(root: "PluginRoot", manifest: "PluginManifest",
                      config: "AppConfig") -> bool:
    """按配置给 ``root`` 装沙箱；返回是否启用。"""
    plugin_node = getattr(config.snapshot, "plugin", None)
    sandbox = getattr(plugin_node, "sandbox", None)
    if not bool(getattr(sandbox, "enabled", True)):
        root.set_sandbox(None)
        return False
    tree = getattr(sandbox, "proxied", None)
    root.set_sandbox(PluginModuleLoader(
        root, tree=tree, allow=manifest.sandbox_allow))
    return True


__all__ = ["configure_sandbox"]
