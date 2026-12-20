# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""适配失败的信号类型。"""
from __future__ import annotations

from typing import Any

from ..sentinels import UNSET


class AdaptFallback(Exception):
    """适配失败的**信号**（不是错误）：``value`` 是替代值。

    ``value`` 为 :data:`~lectora.utils.sentinels.UNSET` 时由调用方取 ``Field.default``。
    配置侧消费方是 ``ConfigSchema``（记诊断 + 回落）；引导侧没有回落语义，
    直接翻成 ``ConfigError``。

    刻意不继承 ``ValueError``：``cli/_main.py`` 会把任何 ``ValueError`` 当
    「配置错误 → 退出」，与「告警后继续跑」冲突。
    """

    def __init__(self, message: str, *, value: Any = UNSET) -> None:
        super().__init__(message)
        self.message: str = message
        self.value: Any = value


__all__ = ["AdaptFallback"]
