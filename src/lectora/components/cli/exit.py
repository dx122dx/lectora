# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""CLI 退出码：唯一词表（文档、帮助、命令实现都引用这里）。"""
from __future__ import annotations

from enum import IntEnum


class Exit(IntEnum):
    """进程退出码。

    ``scripts run`` 是例外：它原样返回脚本的退出码，可能与下表同值。
    """

    OK = 0            # 成功 / 幂等 no-op
    FAIL = 1          # 未分类的运行期失败
    USAGE = 2         # 命令行写法 / 参数格式错误
    CONFIG = 3        # 配置键 / 配置内容错误
    NOT_FOUND = 4     # 目标不存在
    DEPENDENCY = 5    # 依赖 / 环境缺失
    PARTIAL = 6       # 批量操作部分失败
    DENIED = 7        # 鉴权拒绝
    TASK = 8          # 任务执行失败
    INTERRUPT = 130   # Ctrl+C


EXIT_TEXT: dict[Exit, str] = {
    Exit.OK: "成功 / 无需处理",
    Exit.FAIL: "未分类的运行期失败",
    Exit.USAGE: "命令行写法或参数格式错误",
    Exit.CONFIG: "配置键或配置内容错误",
    Exit.NOT_FOUND: "目标不存在",
    Exit.DEPENDENCY: "依赖或环境缺失",
    Exit.PARTIAL: "批量操作部分失败",
    Exit.DENIED: "鉴权拒绝",
    Exit.TASK: "任务执行失败",
    Exit.INTERRUPT: "被中断",
}


__all__ = ["Exit", "EXIT_TEXT"]
