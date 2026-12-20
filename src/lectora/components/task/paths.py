# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""任务目录布局：根目录、分区路径与路径安全校验。"""
from __future__ import annotations

import shutil
from pathlib import Path

from lectora.utils.console import get_logger

_log = get_logger("tasks")

_ZONES = ("temp", "product")


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    continue
    except OSError:
        return total
    return total


def _safe_segment(value: str) -> bool:
    """索引里的 kind / id 会拼进路径，必须拒绝分隔符与 ``..``。"""
    return (bool(value) and value not in (".", "..")
            and "/" not in value and "\\" not in value)


def _rmtree(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
    except OSError as e:
        _log.debug("清理任务目录失败 %s: %s", path, e)
