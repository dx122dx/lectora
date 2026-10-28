# -*- coding: utf-8 -*-
"""配置错误类型与诊断条目。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ...sentinels import UNSET


class ConfigError(ValueError):
    """配置无法使用：解析失败 / 诊断汇总 / 默认值不可用。"""

    def __init__(self, message: str, *,
                 path: Optional[Path] = None) -> None:
        super().__init__(message)
        self.path: Optional[Path] = path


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
        self.message: str = message
        self.value: Any = value


@dataclass(frozen=True)
class ConfigProblem:
    """一条配置诊断：字段路径 + 原因（+ 替代值 / 补充说明 / 就近建议）。

    诊断先存成实例、最后才渲染成文本：宽松模式带「回落为 X」等说明，严格
    模式只说问题本身（那时不回落，是直接退出）。
    """

    path: str
    reason: str
    fallback: Any = UNSET
    note: str = ""
    hint: str = ""

    def text(self, *, strict: bool = False) -> str:
        head = f"{self.path} {self.reason}"
        if self.hint:
            head += self.hint
        if not strict:
            if self.fallback is not UNSET:
                head += f"（回落为 {self.fallback!r}）"
            if self.note:
                head += "；" + self.note
        return head + "。"


class SourceConfigError(ConfigError):
    """sources.json 配置错误。"""


class FormatConfigError(ConfigError):
    """exports.json 配置错误。"""


__all__ = ["ConfigError", "ConfigAdaptFallback", "ConfigProblem",
           "SourceConfigError", "FormatConfigError"]
