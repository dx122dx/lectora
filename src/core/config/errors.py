# -*- coding: utf-8 -*-
"""配置错误类型。"""
from __future__ import annotations

from pathlib import Path
from typing import Optional


class ConfigError(Exception):
    """配置文件存在但无法解析。"""

    def __init__(self, message: str, *,
                 path: Optional[Path] = None) -> None:
        super().__init__(message)
        self.path = path


class SourceConfigError(ConfigError):
    """sources.json 配置错误。"""


class FormatConfigError(ConfigError):
    """exportConfig.json 配置错误。"""


__all__ = ["ConfigError", "SourceConfigError", "FormatConfigError"]
