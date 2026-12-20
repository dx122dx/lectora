# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""配置文件来源：只读盘与合并，不解释键。

键的合法性、值的适配与诊断归 :class:`~lectora.utils.config.ConfigSchema`；
本模块只回答「配置文件里写了什么」。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

from lectora.typecheck import FreeDict
from lectora.utils.console import get_logger
from lectora.utils.config import Problem
from lectora.utils.json import deep_merge, read_json

_log = get_logger("config")


def load_config(
    *,
    config_file: Optional[str | Path] = None,
    data_dir: Optional[str | Path] = None,
) -> FreeDict:
    """读配置来源，返回合并后的普通 dict。

    优先级（从低到高）：
        1. ``data_dir/config.json``（仅当 ``config_file`` 未指定时）
        2. ``config_file``（指定时完全替代上一个来源）

    ``-c`` 覆盖由 schema 合并，不在这里。
    """
    merged: FreeDict = {}

    if config_file is None and data_dir is not None:
        default_cfg = Path(data_dir) / "config.json"
        if default_cfg.is_file():
            merged = deep_merge(merged, read_json(default_cfg))

    if config_file is not None:
        merged = deep_merge(merged, read_json(config_file))

    return merged


def report_problems(problems: Sequence[Problem]) -> None:
    """逐条告警：走正常 logger，由 Session 在日志就绪后调用。"""
    for problem in problems:
        _log.warning("%s", problem.text())


__all__ = ["load_config", "report_problems"]
