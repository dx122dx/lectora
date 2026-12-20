# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""数据源与导出格式的错误类型。"""
from __future__ import annotations

from lectora.utils.errors import ConfigError


class SourceConfigError(ConfigError):
    """sources.json 配置错误。"""


class FormatConfigError(ConfigError):
    """exports.json 配置错误。"""


__all__ = ["SourceConfigError", "FormatConfigError"]
