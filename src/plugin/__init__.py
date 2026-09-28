# -*- coding: utf-8 -*-
"""插件系统：发现、校验、加载、注册。

Phase 1：仅支持文件夹形式的插件；zip 形式留待 Phase 2。
"""
from .manifest import PluginManifest, parse_manifest, SUPPORTED_API_VERSIONS
from .root import PluginRoot
from .registry import PluginRegistry
from .loader import load_plugins, discover_plugins, PluginInfo
from .trust import (
    compute_hash, load_trusted, save_trusted, is_trusted, ask_user,
    make_trusted_entry,
)
from .deps import check_requirements

__all__ = [
    "PluginManifest", "parse_manifest", "SUPPORTED_API_VERSIONS",
    "PluginRoot",
    "PluginRegistry",
    "load_plugins", "discover_plugins", "PluginInfo",
    "compute_hash", "load_trusted", "save_trusted", "is_trusted",
    "ask_user", "make_trusted_entry",
    "check_requirements",
]