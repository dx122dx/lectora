# -*- coding: utf-8 -*-
"""配置错误类型。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ...sentinels import UNSET


class ConfigError(ValueError):
    """配置无法使用：解析失败 / 诊断汇总 / 默认值不可用。"""

    def __init__(self, message: str, *,
                 path: Optional[Path] = None) -> None:
        super().__init__(message)
        self.path = path


class ConfigAdaptFallback(Exception):
    """适配失败的**信号**（不是错误）：``value`` 是替代值。

    ``value`` 为 :data:`~src.sentinels.UNSET` 时由调用方取 ``Field.default``。
    消费方：``load_values``（默认 WARNING + 回落）、``resolve_*``（引导路径没有
    回落语义，翻成 :class:`ConfigError`）。

    刻意不继承 ``ValueError``：``cli/_main.py`` 会把任何 ``ValueError`` 当
    「配置错误 → 退出」，与「告警后继续跑」冲突。
    """

    def __init__(self, message: str, *, value: Any = UNSET) -> None:
        super().__init__(message)
        self.message = message
        self.value = value


class SourceConfigError(ConfigError):
    """sources.json 配置错误。"""


class FormatConfigError(ConfigError):
    """exports.json 配置错误。"""


__all__ = ["ConfigError", "ConfigAdaptFallback",
           "SourceConfigError", "FormatConfigError"]
