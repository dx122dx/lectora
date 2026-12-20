# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""启动参数的 schema 实例。

装载入口与静态类型：

    problems, snapshot = boot_schema.load(raw, overrides, root=root)

``boot_schema`` 的类型（及其快照节点类型）由同目录生成的 ``schema.pyi`` 绑定。
"""
from __future__ import annotations

from lectora.utils.config import ConfigSchema
from .structure import BOOT_FIELDS

boot_schema = ConfigSchema(BOOT_FIELDS)

__all__ = ["boot_schema"]
