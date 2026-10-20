# -*- coding: utf-8 -*-
"""统一任务门面：生命周期 / 进度 / 工作目录 / 取消 / 淘汰 / 身份。"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from src.core.console import Progress
from src.tasks import (MAX_TASKS, STALE_AFTER, TASK_TTL, TaskManager,
                       task_root)


@pytest.fixture
def mgr(tmp_path: Path) -> TaskManager:
    return TaskManager(root=tmp_path / "tasks", render=False)


def _run(mgr: TaskManager, key: str = "k", fn=None, **kw):
    task = mgr.create("demo", key, **kw)
    mgr.submit(task, fn or (lambda _t: None))
    return task


class TestLifecycle:
    def test_create_snapshot(self, mgr):
        t = mgr.create("demo", "k", title="标题")
        s = t.snapshot
        assert (s["kind"], s["key"], s["title"]) == ("demo", "k", "标题")
        assert s["state"] == "pending"
        assert s["id"]
        assert s["persistent"] is False

    def test_submit_finishes(self, mgr):
        t = _run(mgr, fn=lambda x: x.sink(
            Progress(phase="download", done=2, total=4)))
        s = t.wait(2)
        assert s["state"] == "done"
        assert (s["done"], s["total"]) == (2, 4)
        assert s["elapsed"] >= 0

    def test_failure_records_error(self, mgr):
        def boom(_t):
            raise ValueError("坏了")

        t = _run(mgr, fn=boom)
        s = t.wait(2)
        assert s["state"] == "error"
        assert "ValueError" in s["error"]

    def test_submit_twice_rejected(self, mgr):
        t = mgr.create("demo", "k")
        mgr.submit(t, lambda _t: None)
        with pytest.raises(RuntimeError):
            mgr.submit(t, lambda _t: None)

    def test_wait_timeout_returns_snapshot(self, mgr):
        gate = threading.Event()
        t = _run(mgr, fn=lambda _t: gate.wait(2))
        s = t.wait(0.01)
        assert s["state"] == "running"
        gate.set()
        assert t.wait(2)["state"] == "done"


class TestProgress:
    def test_sink_updates_state(self, mgr):
        t = mgr.create("demo", "k")
        t.sink(Progress(phase="download", done=1, total=4, current="a"))
        s = t.snapshot
        assert (s["phase"], s["done"], s["total"], s["current"]) == \
            ("download", 1, 4, "a")

    def test_info_goes_to_logs(self, mgr):
        t = mgr.create("demo", "k")
        t.sink(Progress(phase="info", message="开始"))
        s = t.snapshot
        assert s["message"] == "开始"
        assert any("开始" in line for line in s["logs"])

    def test_done_frame_does_not_finish_task(self, mgr):
        t = mgr.create("demo", "k")
        t.sink(Progress(phase="done"))
        assert t.snapshot["state"] == "pending"

    def test_stage_records_master_lane(self, mgr):
        t = mgr.create("demo", "k")
        with t.stage("总进度", total=3) as st:
            st.advance(1)
            st.advance(1)
        assert t.snapshot["total"] == 3
        assert t.snapshot["state"] == "pending"


class TestWorkDirs:
    def test_layout(self, mgr):
        t = mgr.create("demo", "k")
        p = t.temp_dir("work")
        assert p == mgr.root / "temp" / "demo" / t.id / "work"
        assert p.is_dir()

    def test_temp_removed_on_finish(self, mgr):
        def work(t):
            (t.temp_dir("w") / "a.txt").write_text("x", encoding="utf-8")

        t = _run(mgr, fn=work)
        t.wait(2)
        assert not (mgr.root / "temp" / "demo" / t.id).exists()

    def test_temp_removed_on_failure(self, mgr):
        def work(t):
            (t.temp_dir("w") / "a.txt").write_text("x", encoding="utf-8")
            raise RuntimeError("坏")

        t = _run(mgr, fn=work)
        t.wait(2)
        assert not (mgr.root / "temp" / "demo" / t.id).exists()

    def test_product_kept_and_copy_out_dir(self, mgr, tmp_path):
        def work(t):
            p = t.product_dir() / "a.txt"
            p.write_text("hello", encoding="utf-8")
            t.add_file("a.txt", p)

        t = _run(mgr, fn=work)
        s = t.wait(2)
        assert s["state"] == "done"
        assert Path(s["files"]["a.txt"]).read_text(encoding="utf-8") == "hello"
        assert (mgr.root / "product" / "demo" / t.id / "a.txt").exists()

        out = tmp_path / "out"
        copied = t.copy_out(out)
        assert [p.name for p in copied] == ["a.txt"]
        assert (out / "a.txt").read_text(encoding="utf-8") == "hello"

    def test_copy_out_single_file(self, mgr, tmp_path):
        def work(t):
            p = t.product_dir() / "a.txt"
            p.write_text("x", encoding="utf-8")
            t.add_file("a.txt", p)

        t = _run(mgr, fn=work)
        t.wait(2)
        dest = tmp_path / "renamed.txt"
        assert t.copy_out(dest) == [dest]
        assert dest.read_text(encoding="utf-8") == "x"

    def test_failure_removes_product(self, mgr):
        def work(t):
            (t.product_dir() / "a.txt").write_text("x", encoding="utf-8")
            raise RuntimeError("坏")

        t = _run(mgr, fn=work)
        t.wait(2)
        assert not (mgr.root / "product" / "demo" / t.id).exists()

    def test_add_file_outside_product_rejected(self, mgr, tmp_path):
        t = mgr.create("demo", "k")
        with pytest.raises(ValueError):
            t.add_file("x", tmp_path / "outside.txt")


class TestCancel:
    def test_cancel_running(self, mgr):
        started = threading.Event()

        def loop(t):
            started.set()
            while True:
                t.check_cancel()
                time.sleep(0.01)

        t = _run(mgr, fn=loop)
        assert started.wait(2)
        assert t.cancel() is True
        assert t.wait(2)["state"] == "cancelled"

    def test_cancel_pending(self, mgr):
        t = mgr.create("demo", "k")
        assert t.cancel() is True
        assert t.snapshot["state"] == "cancelled"
        assert t.cancel() is False

    def test_cancel_after_done_is_noop(self, mgr):
        t = _run(mgr)
        t.wait(2)
        assert t.cancel() is False


class TestReuse:
    def test_running_task_reused(self, mgr):
        gate = threading.Event()
        t = _run(mgr, fn=lambda _t: gate.wait(2))
        assert mgr.get_or_create("demo", "k") is t
        gate.set()
        t.wait(2)

    def test_finished_task_replaced(self, mgr):
        t = _run(mgr)
        t.wait(2)
        t2 = mgr.create("demo", "k")
        assert t2 is not t
        assert t2.snapshot["state"] == "pending"

    def test_find_prefers_running(self, mgr):
        gate = threading.Event()
        running = mgr.create("demo", "same")
        mgr.submit(running, lambda _t: gate.wait(2))
        other = mgr.create("other", "same")
        mgr.submit(other, lambda _t: None)
        other.wait(2)
        assert mgr.find("same") is running
        gate.set()
        running.wait(2)


class TestCleanup:
    def test_ttl_expiry(self, mgr):
        t = mgr.create("demo", "k")
        mgr.finish(t)
        assert mgr.cleanup(now=time.monotonic() + TASK_TTL + 1) == 1
        assert mgr.get("demo", "k") is None

    def test_capacity_evicts_oldest_finished(self, mgr):
        for i in range(MAX_TASKS + 5):
            t = mgr.create("demo", f"k{i}")
            mgr.finish(t)
        mgr.cleanup()
        assert len(mgr.list()) <= MAX_TASKS
        assert mgr.get("demo", "k0") is None

    def test_persistent_not_evicted_by_capacity(self, mgr):
        keep = mgr.create("image-cache", "cache", persistent=True)
        mgr.finish(keep)
        for i in range(MAX_TASKS + 5):
            t = mgr.create("demo", f"k{i}")
            mgr.finish(t)
        mgr.cleanup()
        assert mgr.get("image-cache", "cache") is keep

    def test_stale_running_marked_error(self, mgr):
        gate = threading.Event()
        t = _run(mgr, fn=lambda _t: gate.wait(2))
        t.last_progress_at = time.monotonic() - STALE_AFTER - 1
        mgr.cleanup()
        assert t.snapshot["state"] == "error"
        assert "超时" in t.snapshot["error"]
        gate.set()
        t.wait(2)

    def test_persistent_stale_exempt(self, mgr):
        gate = threading.Event()
        t = _run(mgr, persistent=True, fn=lambda _t: gate.wait(2))
        t.last_progress_at = time.monotonic() - STALE_AFTER - 1
        mgr.cleanup()
        assert t.snapshot["state"] == "running"
        gate.set()
        t.wait(2)


class TestToken:
    def test_derive_and_revoke(self, mgr, app_env, root_token):
        app_env()
        from src.security import get_default_security

        sec = get_default_security()
        t = mgr.create("demo", "k", token=root_token)
        tok = t.derive_token(["get://assets/**"], ttl=60)
        assert tok is not None
        assert sec.lookup(tok) is not None

        mgr.finish(t)
        assert sec.lookup(tok) is None

    def test_no_owner_returns_none(self, mgr):
        t = mgr.create("demo", "k")
        assert t.derive_token(["get://assets/**"]) is None


def test_task_root_layout():
    p = task_root("temp", "demo", "abc")
    assert p.parts[-3:] == ("temp", "demo", "abc")
    with pytest.raises(ValueError):
        task_root("bogus", "demo", "abc")
