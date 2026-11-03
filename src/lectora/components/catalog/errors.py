# -*- coding: utf-8 -*-
"""数据源与导出格式的错误类型。"""
from __future__ import annotations

from lectora.utils.errors import ConfigError


class SourceConfigError(ConfigError):
    """sources.json 配置错误。"""


class FormatConfigError(ConfigError):
    """exports.json 配置错误。"""


__all__ = ["SourceConfigError", "FormatConfigError"]
