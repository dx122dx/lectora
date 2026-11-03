# -*- coding: utf-8 -*-
"""引导期：Boot 数据与组件参数容器。

本包只提供数据结构；引导参数的解析与校验属于入口（CLI）。
"""
from __future__ import annotations

from .boot import Boot
from .params import ComponentParams

__all__ = ["Boot", "ComponentParams"]
