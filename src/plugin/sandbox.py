# -*- coding: utf-8 -*-
"""给插件装上沙箱：配置 + 声明 → :class:`PluginModuleLoader`。

开关只有用户能关（``sandbox.enabled``）。名单由用户的 ``sandbox.proxied``
与插件的 ``sandbox.requires`` **并集**合成——放宽的每一处都写在信任确认里，
让用户看到自己放开了什么。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..sandbox.loader import PluginModuleLoader
from ..sandbox.requires import merge_trees

if TYPE_CHECKING:
    from ..core.config import AppConfig
    from .manifest import PluginManifest
    from .root import PluginRoot


def effective_tree(manifest: "PluginManifest",
                   config: "AppConfig") -> tuple[dict[str, Any], list[str]]:
    """合并后的生效名单与放宽说明（展示层复用同一份口径）。"""
    proxied = config.snapshot.sandbox.proxied
    return merge_trees(proxied or {}, manifest.sandbox_requires)


def configure_sandbox(root: "PluginRoot", manifest: "PluginManifest",
                      config: "AppConfig") -> bool:
    """按配置给 ``root`` 装沙箱；返回是否启用。"""
    if not bool(config.snapshot.sandbox.enabled):
        root.set_sandbox(None)
        return False
    try:
        tree, _notes = effective_tree(manifest, config)
    except ValueError as e:
        raise ValueError(
            f"插件 {manifest.id} 的 sandbox.requires 与用户配置 "
            f"sandbox.proxied 冲突：{e}") from e
    root.set_sandbox(PluginModuleLoader(root, tree=tree))
    return True


__all__ = ["configure_sandbox", "effective_tree"]
