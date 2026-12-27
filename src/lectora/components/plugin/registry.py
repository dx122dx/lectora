# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件注册表：已加载插件的诊断与信任上下文。

贡献 Kind 与记录都在 Session 的 ``ContributionsComponent``；这里只保留
manifest / 根目录 / 加载状态 / 发现视图，供插件诊断与加载流程使用。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional

from .manifest import PluginManifest

if TYPE_CHECKING:  # 仅类型：view 与 registry 互相引用的是同一个装配方
    from .root import PluginRoot
    from .view import PluginView


@dataclass
class PluginRegistry:
    """已加载插件的诊断聚合。"""

    manifests: dict[str, PluginManifest] = field(default_factory=dict)
    #: 实际激活插件的根目录（加载时绑定，避免按 id 重查时命中冲突败出条目）
    roots: dict[str, "PluginRoot"] = field(default_factory=dict)
    status: dict[str, str] = field(default_factory=dict)
    #: 发现期冲突等未能归到单个插件 id 的问题（用于诊断，不参与加载）。
    issues: list[str] = field(default_factory=list)
    #: 本次加载所用的视图（发现结果 / 信任表）：诊断命令据此复用同一份快照
    view: Optional["PluginView"] = None


__all__ = ["PluginRegistry"]
