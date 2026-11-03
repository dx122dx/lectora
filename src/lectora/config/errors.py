# -*- coding: utf-8 -*-
"""配置错误类型与诊断条目（公开面；实现见 ``lectora.core.util``）。"""
from __future__ import annotations

from ..core.util.config import AdaptFallback, Problem
from ..core.util.errors import ConfigError

#: 旧名：适配失败的回落信号（与 :class:`AdaptFallback` 同一个对象）。
ConfigAdaptFallback = AdaptFallback

#: 旧名：配置诊断条目（与 :class:`Problem` 同一个对象）。
ConfigProblem = Problem


class SourceConfigError(ConfigError):
    """sources.json 配置错误。"""


class FormatConfigError(ConfigError):
    """exports.json 配置错误。"""


__all__ = ["ConfigError", "ConfigAdaptFallback", "ConfigProblem",
           "SourceConfigError", "FormatConfigError"]
