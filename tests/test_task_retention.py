# -*- coding: utf-8 -*-
"""任务回收选择：TTL / 心跳 / 容量 / 体积的边界。

只测 ``lectora.components.task.retention`` 的纯函数，不落盘、不起线程。
"""
from dataclasses import replace
from pathlib import Path

import pytest

from lectora.core.session import Session
from lectora.components.task import Task, TaskManager, default_task_policy
from lectora.components.task.model import TaskState
from lectora.components.task.retention import (select_expired, select_overflow,
                                select_oversize)


@pytest.fixture
def mgr(tmp_path: Path) -> TaskManager:
    m = TaskManager(root=tmp_path / "tasks", render=False)
    m.bind(Session.current())
    return m


def _policy(**overrides):
    return replace(default_task_policy(), **overrides)


def _task(mgr: TaskManager, key: str = "k", *, kind: str = "demo",
          state: TaskState = TaskState.DONE, **attrs) -> Task:
    task = Task(mgr, f"id-{key}", kind, key)
    task.state = state
    for name, value in attrs.items():
        setattr(task, name, value)
    return task


def _pairs(*tasks: Task) -> list[tuple[tuple[str, str], Task]]:
    return [((t.kind, t.key), t) for t in tasks]


def test_expired_disabled_when_ttl_zero(mgr: TaskManager) -> None:
    task = _task(mgr, finished_at=1.0)
    drop, stale = select_expired(
        _pairs(task), {}, _policy(task_ttl=0.0), 10_000.0, 10_000.0)
    assert (drop, stale) == ([], [])


def test_expired_drops_finished_task_after_ttl(mgr: TaskManager) -> None:
    task = _task(mgr, finished_at=1.0)
    drop, stale = select_expired(
        _pairs(task), {}, _policy(task_ttl=10.0), 100.0, 100.0)
    assert drop == [task]
    assert stale == []


def test_expired_uses_finished_at_table_over_task(mgr: TaskManager) -> None:
    task = _task(mgr, finished_at=1.0)
    drop, _ = select_expired(
        _pairs(task), {("demo", "k"): 95.0},
        _policy(task_ttl=10.0), 100.0, 100.0)
    assert drop == []


def test_stale_skipped_when_persistent(mgr: TaskManager) -> None:
    task = _task(mgr, state=TaskState.RUNNING, persistent=True,
                 last_progress_at=0.0)
    drop, stale = select_expired(
        _pairs(task), {}, _policy(stale_after=5.0), 100.0, 100.0)
    assert (drop, stale) == ([], [])


def test_stale_marks_silent_running_task(mgr: TaskManager) -> None:
    task = _task(mgr, state=TaskState.RUNNING, last_progress_at=0.0)
    drop, stale = select_expired(
        _pairs(task), {}, _policy(stale_after=5.0), 100.0, 100.0)
    assert drop == []
    assert stale == [task]


def test_product_ttl_anchor_takes_last_access(mgr: TaskManager) -> None:
    task = _task(mgr, files={"a.txt": "x"}, finished_wall=0.0,
                 last_access_wall=95.0)
    policy = _policy(product_ttl=10.0, web_product_ttl=100.0)
    assert select_expired(_pairs(task), {}, policy, 0.0, 100.0)[0] == []
    assert select_expired(_pairs(task), {}, policy, 0.0, 106.0)[0] == [task]


def test_web_product_uses_web_ttl(mgr: TaskManager) -> None:
    task = _task(mgr, files={"a.txt": "x"}, web=True,
                 finished_wall=0.0, last_access_wall=0.0)
    policy = _policy(product_ttl=1000.0, web_product_ttl=5.0)
    assert select_expired(_pairs(task), {}, policy, 0.0, 10.0)[0] == [task]


def test_overflow_disabled_when_max_tasks_zero(mgr: TaskManager) -> None:
    tasks = [_task(mgr, "a"), _task(mgr, "b")]
    assert select_overflow(tasks, _policy(max_tasks=0)) == []


def test_overflow_picks_oldest_productless(mgr: TaskManager) -> None:
    old = _task(mgr, "old", finished_at=1.0)
    mid = _task(mgr, "mid", finished_at=2.0)
    new = _task(mgr, "new", finished_at=3.0)
    kept = _task(mgr, "kept", finished_at=0.0, persistent=True)
    product = _task(mgr, "product", finished_at=0.0,
                    files={"a.txt": "x"})
    running = _task(mgr, "running", state=TaskState.RUNNING)
    tasks = [old, mid, new, kept, product, running]
    assert select_overflow(tasks, _policy(max_tasks=3)) == [old, mid, new]


def test_oversize_evicts_oldest_until_within_limit(mgr: TaskManager) -> None:
    old = _task(mgr, "old", finished_wall=1.0, product_size=60,
                files={"a": "x"})
    mid = _task(mgr, "mid", finished_wall=2.0, product_size=50,
                files={"a": "x"})
    new = _task(mgr, "new", finished_wall=3.0, product_size=10,
                files={"a": "x"})
    tasks = [old, mid, new]
    assert select_oversize(tasks, _policy(product_max_size=100)) == [old]


def test_oversize_disabled_when_limit_zero(mgr: TaskManager) -> None:
    task = _task(mgr, product_size=999, files={"a": "x"})
    assert select_oversize([task], _policy(product_max_size=0)) == []
