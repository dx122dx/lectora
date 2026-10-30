# -*- coding: utf-8 -*-
"""任务回收策略：TTL / 心跳 / 容量 / 体积选择与孤儿目录清理。

选择函数是纯函数：只由入参决定结果，不改任务状态。调用方必须在同一个
``TaskManager._lock`` 临界区内完成「选择 + 删除」，避免选完被并发插入改掉。
"""
from __future__ import annotations

from pathlib import Path

from .model import Task, TaskState, _has_product
from .paths import _rmtree
from .policy import TaskPolicy


def select_expired(tasks: list[tuple[tuple[str, str], Task]],
                   finished_at: dict[tuple[str, str], float],
                   policy: TaskPolicy, now_mono: float,
                   now_wall: float) -> tuple[list[Task], list[Task]]:
    """挑出 TTL / 心跳超时的任务。

    返回 ``(要删的, 心跳超时判死的)``：后者只转成 ERROR 并回收 temp，
    产物仍按 TTL 走后续淘汰。
    """
    drop: list[Task] = []
    stale: list[Task] = []
    for key, task in tasks:
        if task.state in (TaskState.PENDING, TaskState.RUNNING):
            if (not task.persistent
                    and policy.stale_after > 0
                    and now_mono - task.last_progress_at
                    > policy.stale_after):
                stale.append(task)
            continue
        finished = finished_at.get(key, task.finished_at)
        if _has_product(task):
            ttl = (policy.web_product_ttl if task.web
                   else policy.product_ttl)
            anchor = max(task.finished_wall, task.last_access_wall)
            if ttl > 0 and now_wall - anchor > ttl:
                drop.append(task)
        elif (policy.task_ttl > 0 and finished
              and now_mono - finished > policy.task_ttl):
            drop.append(task)
    return drop, stale


def select_overflow(tasks: list[Task], policy: TaskPolicy) -> list[Task]:
    """容量淘汰候选：无产物的结束态任务，按完成时间从旧到新。"""
    if policy.max_tasks <= 0:
        return []
    overflow = len(tasks) - policy.max_tasks
    if overflow <= 0:
        return []
    ended = sorted(
        (t for t in tasks
         if t.state not in (TaskState.PENDING, TaskState.RUNNING)
         and not t.persistent and not _has_product(t)),
        key=lambda t: t.finished_at)
    return ended[:overflow]


def select_oversize(tasks: list[Task], policy: TaskPolicy) -> list[Task]:
    """总量超限时按完成时间从旧到新挑出要删的任务。"""
    limit = policy.product_max_size
    if limit <= 0:
        return []
    products = [t for t in tasks if _has_product(t)]
    total = sum(max(0, t.product_size) for t in products)
    if total <= limit:
        return []
    out: list[Task] = []
    for task in sorted(products, key=lambda t: t.finished_wall):
        if total <= limit:
            break
        out.append(task)
        total -= max(0, task.product_size)
    return out


def prune_temp_orphans(root: Path, live: set[tuple[str, str]],
                       policy: TaskPolicy, now_wall: float) -> None:
    """清理任务表里没有、且超过 TTL 的 temp 目录（崩溃残留）。"""
    ttl = policy.task_ttl
    if ttl <= 0:
        return
    temp_root = root / "temp"
    if not temp_root.is_dir():
        return
    cutoff = now_wall - ttl
    for path in temp_root.glob("*/*"):
        if not path.is_dir():
            continue
        if (path.parent.name, path.name) in live:
            continue
        try:
            if path.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        _rmtree(path)


def prune_product_orphans(root: Path, known: set[tuple[str, str]],
                          policy: TaskPolicy, now_wall: float) -> None:
    """清理索引里没有归属、且超过宽限期的 product 目录。"""
    cutoff_span = max(policy.product_ttl, policy.orphan_grace)
    if cutoff_span <= 0:
        return
    product_root = root / "product"
    if not product_root.is_dir():
        return
    cutoff = now_wall - cutoff_span
    for path in product_root.glob("*/*"):
        if not path.is_dir():
            continue
        if (path.parent.name, path.name) in known:
            continue
        try:
            if path.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        _rmtree(path)
