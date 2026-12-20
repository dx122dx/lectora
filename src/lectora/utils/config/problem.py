# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""配置诊断条目与渲染。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from ..sentinels import UNSET


@dataclass(frozen=True)
class Problem:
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


def render_problems(problems: Sequence[Problem], *, strict: bool = False,
                    title: str = "配置文件校验失败。",
                    prefix: str = "") -> str:
    """诊断列表 → 文本（严格模式只说问题本身，不提回落）。

    ``title`` / ``prefix`` 让同一套渲染服务启动参数（``-D``）等其它来源。
    """
    body = "\n  ".join(prefix + p.text(strict=strict) for p in problems)
    return f"{title}\n  {body}"


__all__ = ["Problem", "render_problems"]
