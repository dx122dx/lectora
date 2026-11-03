# -*- coding: utf-8 -*-
"""引导期：启动参数的声明表 / schema、Boot 数据与组件参数容器。

本包只提供数据结构与装配；引导参数的解析与校验属于入口（CLI）。
"""
from __future__ import annotations

from .boot import Boot, load_boot
from .params import ComponentParams
from .structure import BOOT_FIELDS, BOOT_KEYS

__all__ = ["Boot", "BOOT_FIELDS", "BOOT_KEYS", "ComponentParams", "load_boot"]
