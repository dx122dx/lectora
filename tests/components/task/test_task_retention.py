# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""任务回收选择：TTL / 心跳 / 容量 / 体积的边界。

回收选择是 ``TaskManager`` 的方法：任务表与策略都是宿主状态，调用方不再手工
搬运。这里只钉选择结果，不落盘、不起线程。
"""
from pathlib import Path

import pytest

from lectora.core.session import Session
from lectora.components.task import Task, TaskManager
from lectora.components.task.model import TaskState
from tests.support import make_task_policy


def _mgr(tmp_path: Path, **policy_overrides) -> TaskManager:
    m = TaskManager(tmp_path / "tasks", make_task_policy(**policy_overrides),
                    render=False)
    m.bind(Session.current())
    return m


@pytest.fixture
def mgr(tmp_path: Path) -> TaskManager:
    return _mgr(tmp_path)


def _task(mgr: TaskManager, key: str = "k", *, kind: str = "demo",
          state: TaskState = TaskState.DONE, **attrs) -> Task:
    task = Task(mgr, f"id-{key}", kind, key)
    task.state = state
    for name, value in attrs.items():
        setattr(task, name, value)
    mgr._tasks[(kind, key)] = task
    return task


def test_expired_disabled_when_ttl_zero(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, task_ttl=0.0)
    _task(mgr, finished_at=1.0)
    drop, stale = mgr._select_expired(10_000.0, 10_000.0)
    assert (drop, stale) == ([], [])


def test_expired_drops_finished_task_after_ttl(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, task_ttl=10.0)
    task = _task(mgr, finished_at=1.0)
    drop, stale = mgr._select_expired(100.0, 100.0)
    assert drop == [task]
    assert stale == []


def test_expired_uses_finished_at_table_over_task(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, task_ttl=10.0)
    _task(mgr, finished_at=1.0)
    mgr._finished_at[("demo", "k")] = 95.0
    drop, _ = mgr._select_expired(100.0, 100.0)
    assert drop == []


def test_stale_skipped_when_persistent(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, stale_after=5.0)
    _task(mgr, state=TaskState.RUNNING, persistent=True, last_progress_at=0.0)
    drop, stale = mgr._select_expired(100.0, 100.0)
    assert (drop, stale) == ([], [])


def test_stale_marks_silent_running_task(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, stale_after=5.0)
    task = _task(mgr, state=TaskState.RUNNING, last_progress_at=0.0)
    drop, stale = mgr._select_expired(100.0, 100.0)
    assert drop == []
    assert stale == [task]


def test_product_ttl_anchor_takes_last_access(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, product_ttl=10.0, web_product_ttl=100.0)
    task = _task(mgr, files={"a.txt": "x"}, finished_wall=0.0,
                 last_access_wall=95.0)
    assert mgr._select_expired(0.0, 100.0)[0] == []
    assert mgr._select_expired(0.0, 106.0)[0] == [task]


def test_web_product_uses_web_ttl(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, product_ttl=1000.0, web_product_ttl=5.0)
    task = _task(mgr, files={"a.txt": "x"}, web=True,
                 finished_wall=0.0, last_access_wall=0.0)
    assert mgr._select_expired(0.0, 10.0)[0] == [task]


def test_overflow_disabled_when_max_tasks_zero(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, max_tasks=0)
    _task(mgr, "a")
    _task(mgr, "b")
    assert mgr._select_overflow() == []


def test_overflow_picks_oldest_productless(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, max_tasks=3)
    old = _task(mgr, "old", finished_at=1.0)
    mid = _task(mgr, "mid", finished_at=2.0)
    new = _task(mgr, "new", finished_at=3.0)
    _task(mgr, "kept", finished_at=0.0, persistent=True)
    _task(mgr, "product", finished_at=0.0, files={"a.txt": "x"})
    _task(mgr, "running", state=TaskState.RUNNING)
    assert mgr._select_overflow() == [old, mid, new]


def test_oversize_evicts_oldest_until_within_limit(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, product_max_size=100)
    old = _task(mgr, "old", finished_wall=1.0, product_size=60,
                files={"a": "x"})
    _task(mgr, "mid", finished_wall=2.0, product_size=50, files={"a": "x"})
    _task(mgr, "new", finished_wall=3.0, product_size=10, files={"a": "x"})
    assert mgr._select_oversize() == [old]


def test_oversize_disabled_when_limit_zero(tmp_path: Path) -> None:
    mgr = _mgr(tmp_path, product_max_size=0)
    _task(mgr, product_size=999, files={"a": "x"})
    assert mgr._select_oversize() == []
