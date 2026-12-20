# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件系统：视图（发现 / 信任）+ 加载（导入代码 / 登记贡献）。

两段式：``PluginView`` 只读盘（不 import 插件代码），``load_plugins`` 基于同一
份视图导入代码。诊断命令只用视图，因此「不执行插件代码」是结构性的。
"""
from .manifest import PluginManifest, parse_manifest, SUPPORTED_API_VERSIONS
from .root import PluginRoot
from .registry import PluginRegistry
from .view import PluginInfo, PluginView
from .loader import load_plugins
from .trust import (
    compute_hash, load_trusted, save_trusted, is_trusted, ask_user,
    make_trusted_entry,
)
__all__ = [
    "PluginManifest", "parse_manifest", "SUPPORTED_API_VERSIONS",
    "PluginRoot",
    "PluginRegistry",
    "PluginView", "PluginInfo",
    "load_plugins",
    "compute_hash", "load_trusted", "save_trusted", "is_trusted",
    "ask_user", "make_trusted_entry",
]
