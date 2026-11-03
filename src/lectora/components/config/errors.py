# -*- coding: utf-8 -*-
"""配置错误类型与诊断条目的公开面。

适配失败信号与诊断条目实现在 :mod:`lectora.utils.config`；数据源与导出格式
的错误在 :mod:`lectora.components.catalog.errors`。
"""
from __future__ import annotations

from lectora.utils.errors import ConfigError

__all__ = ["ConfigError"]
