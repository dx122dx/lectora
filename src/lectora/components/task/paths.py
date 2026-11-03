# -*- coding: utf-8 -*-
"""任务目录布局：根目录、分区路径与路径安全校验。"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from lectora.utils.console import get_logger, warn_once

_log = get_logger("tasks")

_ZONES = ("temp", "product")


def tasks_root() -> Path:
    """任务根目录：``Session.paths.tasks_dir``（配置 ``tasks.dir``）。

    ``TaskManager`` 在构造期调用一次并固化；完全没有 Session（单测）时退回
    系统临时目录。
    """
    try:
        from lectora.core.session import current
        sess = current()
    except Exception:
        warn_once(_log, "task.paths.no-session",
                  "环境缺失：任务根目录退回系统临时目录")
        return Path(tempfile.gettempdir()) / "reader-tasks"

    return Path(sess.paths.tasks_dir)


def task_root(zone: str, kind: str, task_id: str) -> Path:
    """``tasks/<zone>/<kind>/<task-id>``（zone ∈ temp / product）。"""
    if zone not in _ZONES:
        raise ValueError(f"未知任务分区：{zone!r}（可选：{', '.join(_ZONES)}）")
    return tasks_root() / zone / kind / task_id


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
