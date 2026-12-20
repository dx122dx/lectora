# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""源更新状态：``data/lock/sources-lock.json`` 的读写与到期判定。

按源标识记录最近一次成功 / 尝试的时间、当时版本与连续失败次数。读取一律宽容
（文件缺失 / 损坏 / 条目形态不对都按「无记录」处理），写入走原子替换 —— 这份
状态只决定「要不要再更新一次」，不该因为它自己出问题而中断更新。

判定顺序：

1. 无记录 → 到期；
2. 连续失败达到 ``max_failures`` 且版本未变 → 跳过（版本变了重新给机会）；
3. 距上次尝试不足 ``minimal_interval``（失败也计入）→ 不到期；
4. 版本与上次成功不一致 → 到期；
5. 距上次成功达到 ``interval`` → 到期；``interval`` 为 0 = 不做间隔限制。

各字段 ``0`` 一律表示「不限制」。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, TypedDict, cast

from lectora.components.catalog import UpdatePolicy
from lectora.utils.console import get_logger
from lectora.typecheck import check_meta
from lectora.utils.json import write_json_atomic

_log = get_logger("pipeline.sources_lock")


class LockedAttempt(TypedDict):
    """一次尝试的落盘记录。"""

    version: int
    time: str
    succeeded: bool


class LockEntry(TypedDict, total=False):
    """单个源的状态；两段记录同构，``failures`` 是跨尝试的连续失败计数。"""

    last_success: LockedAttempt
    last_attempt: LockedAttempt
    failures: int


def now_iso() -> str:
    """落盘时间：带时区的 ISO 8601（秒级），与信任表同口径。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_time(text: Any) -> Optional[datetime]:
    """ISO 时间 → datetime；无时区按 UTC，解析失败返回 ``None``。"""
    try:
        value = datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def load(path: Path) -> dict[str, LockEntry]:
    """读状态表：任何异常都退化成空表，不中断调用方。"""
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _log.debug("sources-lock 读取失败，按空表处理：%s", path)
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(name): cast(LockEntry, entry)
            for name, entry in raw.items() if isinstance(entry, dict)}


def save(path: Path, table: dict[str, LockEntry]) -> None:
    """原子写回（半写会让下一次启动整体丢弃该表）。"""
    for name, entry in table.items():
        check_meta(entry, LockEntry, where=f"sources-lock/{name}")
    write_json_atomic(path, table)


def failures_blocked(version: int, policy: UpdatePolicy,
                     entry: Optional[LockEntry]) -> bool:
    """连续失败是否已达上限（版本没变才封顶；版本变了重新给机会）。"""
    if not entry or not policy.max_failures:
        return False
    success = entry.get("last_success") or {}
    failures = int(entry.get("failures") or 0)
    return (failures >= policy.max_failures
            and int(success.get("version") or 0) == version)


def is_due(version: int, policy: UpdatePolicy,
           entry: Optional[LockEntry], *,
           now: Optional[datetime] = None) -> bool:
    """该源是否到期（判定顺序见模块 docstring）。"""
    if not entry:
        return True

    success = entry.get("last_success") or {}
    attempt = entry.get("last_attempt") or {}
    success_version = int(success.get("version") or 0)
    current = now or datetime.now(timezone.utc)

    if failures_blocked(version, policy, entry):
        return False

    attempt_at = parse_time(attempt.get("time"))
    if policy.minimal_interval and attempt_at is not None:
        elapsed = (current - attempt_at).total_seconds()
        if elapsed < policy.minimal_interval:
            return False

    if not success:
        return True                    # 从未成功过
    if success_version != version:
        return True                    # 源定义变了
    if not policy.interval:
        return True                    # 0 = 不做间隔限制

    success_at = parse_time(success.get("time"))
    if success_at is None:
        return True                    # 时间坏了按无记录处理
    return (current - success_at).total_seconds() >= policy.interval


def record(table: dict[str, LockEntry], name: str, version: int,
           succeeded: bool, *, now: Optional[datetime] = None) -> None:
    """把一次尝试写进表（就地修改）：成功刷新成功段，失败累加计数。"""
    entry = cast(LockEntry, dict(table.get(name) or {}))
    previous = entry.get("last_attempt") or entry.get("last_success") or {}
    if previous and int(previous.get("version") or 0) != version:
        entry["failures"] = 0          # 版本变化 → 连续失败重新计数
    stamp: LockedAttempt = {
        "version": version,
        "time": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "succeeded": succeeded,
    }
    entry["last_attempt"] = stamp
    if succeeded:
        entry["last_success"] = dict(stamp)     # type: ignore[typeddict-item]
        entry["failures"] = 0
    else:
        entry["failures"] = int(entry.get("failures") or 0) + 1
    table[name] = entry


__all__ = [
    "LockedAttempt", "LockEntry", "failures_blocked", "is_due",
    "load", "now_iso", "parse_time", "record", "save",
]
