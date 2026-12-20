# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""core 共享错误类型。"""
from __future__ import annotations

from pathlib import Path
from typing import Optional


class ConfigError(ValueError):
    """配置无法使用：解析失败 / 诊断汇总 / 默认值不可用。

    JSON IO 抛出的就是这一类，配置层直接复用同一个类 —— 拆成两个类会让
    现有 ``except ConfigError`` 漏掉 IO 失败。
    """

    def __init__(self, message: str, *,
                 path: Optional[Path] = None) -> None:
        super().__init__(message)
        self.path: Optional[Path] = path


__all__ = ["ConfigError"]
