# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""引导期：启动参数的声明表 / schema 与 Boot 数据。

本包只提供数据结构与装配；引导参数的解析与校验属于入口（CLI）。
"""
from __future__ import annotations

from .boot import Boot, load_boot
from .structure import BOOT_FIELDS, BOOT_KEYS

__all__ = ["Boot", "BOOT_FIELDS", "BOOT_KEYS", "load_boot"]
