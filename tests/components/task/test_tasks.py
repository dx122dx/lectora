# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一任务门面：生命周期 / 进度 / 工作目录 / 取消 / 淘汰 / 身份。"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from lectora.utils.console import Progress
from lectora.components.task import Task, TaskManager, TaskPolicy
from lectora.components.task.model import _LaneSpeed
from lectora.core.session import Session
from tests.support import make_task_policy
from lectora.components.security import TokenKind
from lectora.components.security.component import SecurityComponent


def _policy(**overrides) -> TaskPolicy:
    return make_task_policy(**overrides)


@pytest.fixture
def mgr(tmp_path: Path) -> TaskManager:
    m = TaskManager(tmp_path / "tasks", make_task_policy(), render=False)
    m.bind(Session.current())
    return m


def _run(mgr: TaskManager, key: str = "k", fn=None, **kw):
    task = mgr.create("demo", key, **kw)
    mgr.submit(task, fn or (lambda _t: None))
    return task


class TestLaneSpeed:
    def test_window_evicts_old_samples(self):
        speed = _LaneSpeed()
        key = ("download", "", "count", 100)
        speed.record(0.0, 0, 100, key, show_eta=True)
        speed.record(10.0, 10, 100, key, show_eta=True)
        speed.record(21.0, 21, 100, key, show_eta=True)
        assert speed.eta == pytest.approx(79.0)

    def test_key_change_and_regression_reset_samples(self):
        speed = _LaneSpeed()
        key = ("download", "", "count", 100)
        speed.record(0.0, 0, 100, key, show_eta=True)
        speed.record(2.0, 20, 100, key, show_eta=True)
        assert speed.eta == pytest.approx(8.0)
        other = ("download", "下一步", "count", 100)
        speed.record(3.0, 30, 100, other, show_eta=True)
        assert speed.eta is None
        speed.record(5.0, 50, 100, other, show_eta=True)
        assert speed.eta == pytest.approx(5.0)
        speed.record(6.0, 0, 100, other, show_eta=True)
        assert speed.eta is None

    def test_done_frame_clears_eta(self, mgr, monkeypatch):
        clock = [1000.0]
        monkeypatch.setattr(time, "monotonic", lambda: clock[0])
        t = mgr.create("demo", "k")
        t.sink(Progress(phase="download", depth=1, title="下载",
                        done=0, total=100))
        clock[0] += 2.0
        t.sink(Progress(phase="download", depth=1, title="下载",
                        done=20, total=100))
        assert t.snapshot["stages"][0]["eta"] == pytest.approx(8.0)
        t.sink(Progress(phase="done", depth=1))
        assert t.snapshot["stages"] == []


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

    def test_nested_stage_keeps_main_phase(self, mgr):
        t = mgr.create("demo", "k")
        with t.stage("总进度", total=3) as master:
            assert t.snapshot["phase"] == "总进度"
            with master.child("分包下载", total=4, tick=0) as sub:
                sub.advance(1, current="part1.txt")
                snap = t.snapshot
                assert snap["phase"] == "总进度"
                assert snap["phase"] != snap["stages"][0]["title"]
                assert (snap["done"], snap["total"]) == (0, 3)
                st = snap["stages"][0]
                assert (st["depth"], st["phase"], st["title"]) == \
                    (1, "progress", "分包下载")
                assert (st["mode"], st["done"], st["total"],
                        st["current"]) == ("count", 1, 4, "part1.txt")
            assert t.snapshot["phase"] == "总进度"
            assert t.snapshot["stages"] == []
            master.update(done=1, force=True)
        assert t.snapshot["done"] == 1

    def test_new_stage_resets_main_progress(self, mgr):
        t = mgr.create("export", "k")
        with t.stage("载入章节", total=10, tick=0) as st:
            st.update(done=10, current="章节")
        t.sink(Progress(phase="progress", title="总进度", total=4,
                        done=0, current=""))
        s = t.snapshot
        assert (s["phase"], s["done"], s["total"], s["current"]) == \
            ("总进度", 0, 4, "")

    def test_warm_progress_keeps_warm_phase_and_runs(self, mgr):
        t = mgr.create("image-cache", "image-cache", title="图片预热",
                       persistent=True)
        assert t.snapshot["state"] == "pending"
        mgr.start(t)
        t.sink(Progress(phase="warm", done=2, total=5))
        s = t.snapshot
        assert s["state"] == "running"
        assert s["phase"] == "warm"
        assert (s["done"], s["total"]) == (2, 5)
        mgr.finish(t)
        s = t.snapshot
        assert s["state"] == "done"
        assert s["phase"] == "warm"

    def test_progress_mode_auto_and_explicit(self, mgr):
        t = mgr.create("demo", "k")
        t.sink(Progress(phase="download", bytes_done=1024, bytes_total=4096))
        s = t.snapshot
        assert (s["mode"], s["done"], s["total"]) == ("bytes", 1024, 4096)
        t.sink(Progress(phase="download", depth=1, title="字节",
                        bytes_done=1024, bytes_total=4096, mode="bytes"))
        assert t.snapshot["stages"][0]["mode"] == "bytes"

        t.sink(Progress(phase="download", done=2, total=4, bytes_done=1024))
        s = t.snapshot
        assert (s["mode"], s["done"], s["total"]) == ("count", 2, 4)

        t.sink(Progress(phase="download", mode="bytes", done=2, total=4,
                        bytes_done=2048, bytes_total=4096))
        s = t.snapshot
        assert (s["mode"], s["done"], s["total"]) == ("bytes", 2048, 4096)
        t.sink(Progress(phase="download", depth=1, title="字节", mode="bytes",
                        done=2, total=4, bytes_done=2048, bytes_total=4096))
        assert t.snapshot["stages"][0]["mode"] == "bytes"

    def test_eta_default_only_substages_and_explicit_override(self, mgr,
                                                              monkeypatch):
        clock = [1000.0]
        monkeypatch.setattr(time, "monotonic", lambda: clock[0])
        t = mgr.create("demo", "k")

        t.sink(Progress(phase="download", done=0, total=100))
        clock[0] += 2.0
        t.sink(Progress(phase="download", done=20, total=100))
        assert t.snapshot["eta"] is None

        t.sink(Progress(phase="download", depth=1, title="下载", done=0,
                        total=100))
        clock[0] += 2.0
        t.sink(Progress(phase="download", depth=1, title="下载", done=20,
                        total=100))
        assert t.snapshot["stages"][0]["eta"] == pytest.approx(8.0)

        t.sink(Progress(phase="download", title="主下载", show_eta=True,
                        done=0, total=100))
        clock[0] += 2.0
        t.sink(Progress(phase="download", title="主下载", show_eta=True,
                        done=20, total=100))
        assert t.snapshot["eta"] == pytest.approx(8.0)

        t.sink(Progress(phase="download", depth=1, title="下载 B",
                        show_eta=False, done=0, total=100))
        clock[0] += 2.0
        t.sink(Progress(phase="download", depth=1, title="下载 B",
                        show_eta=False, done=20, total=100))
        assert t.snapshot["stages"][0]["eta"] is None

        t.sink(Progress(phase="download", title="主下载 B", show_eta=True,
                        done=0, total=0))
        clock[0] += 2.0
        t.sink(Progress(phase="download", title="主下载 B", show_eta=True,
                        done=20, total=0))
        assert t.snapshot["eta"] is None

    def test_done_frame_clears_current_stage(self, mgr):
        t = mgr.create("demo", "k")
        t.sink(Progress(phase="download", done=1, total=4, current="part1.txt"))
        assert t.snapshot["current"] == "part1.txt"
        t.sink(Progress(phase="download", depth=1, title="下载",
                        done=1, total=2, current="chunk1"))
        assert t.snapshot["stages"][0]["current"] == "chunk1"

        t.sink(Progress(phase="done", depth=1))
        assert t.snapshot["current"] == ""
        assert t.snapshot["stages"] == []
        assert t.snapshot["state"] == "pending"

        t.sink(Progress(phase="download", done=2, total=4, current="part2.txt"))
        assert t.snapshot["current"] == "part2.txt"
        t.sink(Progress(phase="done", depth=0))
        assert t.snapshot["current"] == ""
        assert t.snapshot["state"] == "pending"

        t.sink(Progress(phase="download", done=3, total=4, current="part3.txt"))
        mgr.finish(t)
        assert t.snapshot["current"] == ""

    def test_task_logs_capture_task_scoped_logger_records(self, mgr):
        logger = logging.getLogger("reader.pipeline.source")
        prev = logger.level
        logger.setLevel(logging.INFO)
        try:
            def work(_t):
                logger.info("来源日志")
                from lectora.utils.log_scope import tag_scope
                with tag_scope("ns:src"):
                    logger.info("带标签日志")

            t = _run(mgr, fn=work)
            t.wait(2)
            logs = t.snapshot["logs"]
            assert any("来源日志" in line for line in logs), logs
            assert any("[ns:src]" in line and "带标签日志" in line
                       for line in logs), logs
            logger.info("任务外日志")
            assert not any("任务外日志" in line
                           for line in t.snapshot["logs"])
        finally:
            logger.setLevel(prev)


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


class TestDelete:
    def test_delete_finished_removes_record_and_files(self, mgr):
        def work(t):
            p = t.product_dir() / "a.txt"
            p.write_text("x", encoding="utf-8")
            t.add_file("a.txt", p)
            (t.temp_dir("w") / "part").write_text("y", encoding="utf-8")

        t = _run(mgr, fn=work)
        t.wait(2)
        assert mgr.delete("demo", "k") is True
        assert mgr.get("demo", "k") is None
        assert mgr.list(kind="demo") == []
        assert not (mgr.root / "product" / "demo" / t.id).exists()
        assert not (mgr.root / "temp" / "demo" / t.id).exists()
        assert mgr.delete("demo", "k") is False

    def test_delete_pending_task_is_cancelled_and_cleaned(self, mgr):
        t = mgr.create("demo", "k")
        (t.temp_dir("w") / "a").write_text("x", encoding="utf-8")
        assert mgr.delete("demo", "k") is True
        assert mgr.get("demo", "k") is None
        assert not (mgr.root / "temp" / "demo" / t.id).exists()

    def test_delete_running_hides_now_and_cleans_after_exit(self, mgr):
        started = threading.Event()
        release = threading.Event()

        def work(t):
            (t.product_dir() / "a.txt").write_text("x", encoding="utf-8")
            started.set()
            release.wait(2)

        t = _run(mgr, fn=work)
        assert started.wait(2)
        assert mgr.delete("demo", "k") is True
        assert mgr.get("demo", "k") is None
        assert mgr.find("k") is None
        assert mgr.list(kind="demo") == []
        assert (mgr.root / "product" / "demo" / t.id).exists()
        release.set()
        t.wait(2)
        assert not (mgr.root / "product" / "demo" / t.id).exists()
        assert not (mgr.root / "temp" / "demo" / t.id).exists()

    def test_delete_running_cancels_cooperatively(self, mgr):
        started = threading.Event()

        def loop(t):
            started.set()
            while True:
                t.check_cancel()
                time.sleep(0.01)

        t = _run(mgr, fn=loop)
        assert started.wait(2)
        assert mgr.delete("demo", "k") is True
        t.wait(2)
        assert mgr.get("demo", "k") is None
        assert not (mgr.root / "product" / "demo" / t.id).exists()

    def test_delete_does_not_break_new_task_same_key(self, mgr):
        gate = threading.Event()

        def work(_t):
            gate.wait(2)

        old = _run(mgr, fn=work)
        assert mgr.delete("demo", "k") is True
        new = mgr.create("demo", "k")
        assert new is not old
        mgr.finish(new)
        assert mgr.get("demo", "k") is new
        gate.set()
        old.wait(2)
        assert mgr.get("demo", "k") is new
        assert not (mgr.root / "temp" / "demo" / old.id).exists()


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
        assert mgr.cleanup(now=time.monotonic()
                           + mgr.policy.task_ttl + 1) == 1
        assert mgr.get("demo", "k") is None

    def test_capacity_evicts_oldest_finished(self, mgr):
        for i in range(mgr.policy.max_tasks + 5):
            t = mgr.create("demo", f"k{i}")
            mgr.finish(t)
        mgr.cleanup()
        assert len(mgr.list()) <= mgr.policy.max_tasks
        assert mgr.get("demo", "k0") is None

    def test_persistent_not_evicted_by_capacity(self, mgr):
        keep = mgr.create("image-cache", "cache", persistent=True)
        mgr.finish(keep)
        for i in range(mgr.policy.max_tasks + 5):
            t = mgr.create("demo", f"k{i}")
            mgr.finish(t)
        mgr.cleanup()
        assert mgr.get("image-cache", "cache") is keep

    def test_stale_running_marked_error(self, mgr):
        gate = threading.Event()
        t = _run(mgr, fn=lambda _t: gate.wait(2))
        t.last_progress_at = time.monotonic() - mgr.policy.stale_after - 1
        mgr.cleanup()
        assert t.snapshot["state"] == "error"
        assert "超时" in t.snapshot["error"]
        gate.set()
        t.wait(2)

    def test_persistent_stale_exempt(self, mgr):
        gate = threading.Event()
        t = _run(mgr, persistent=True, fn=lambda _t: gate.wait(2))
        t.last_progress_at = time.monotonic() - mgr.policy.stale_after - 1
        mgr.cleanup()
        assert t.snapshot["state"] == "running"
        gate.set()
        t.wait(2)


class TestPersistence:
    def test_index_survives_restart(self, tmp_path):
        root = tmp_path / "tasks"
        mgr = TaskManager(root, make_task_policy(), render=False)
        t = mgr.create("export", "k")
        p = t.product_dir() / "a.txt"
        p.write_text("hello", encoding="utf-8")
        t.add_file("a.txt", p)
        mgr.finish(t)
        assert (root / "index.json").is_file()

        mgr2 = TaskManager(root, make_task_policy(), render=False)
        restored = mgr2.get("export", "k")
        assert restored is not None
        snap = restored.snapshot
        assert snap["state"] == "done"
        assert snap["files"]["a.txt"] == str(p)
        assert Path(snap["files"]["a.txt"]).read_text(
            encoding="utf-8") == "hello"

    def test_running_entry_interrupted_on_restart(self, tmp_path):
        root = tmp_path / "tasks"
        mgr = TaskManager(root, make_task_policy(), render=False)
        t = mgr.create("export", "k")
        (t.temp_dir("out") / "part").write_text("x", encoding="utf-8")
        t.product_dir()

        mgr2 = TaskManager(root, make_task_policy(), render=False)
        assert mgr2.get("export", "k") is None
        assert not (root / "temp" / "export" / t.id).exists()
        assert not (root / "product" / "export" / t.id).exists()

    def test_task_without_dirs_not_persisted(self, tmp_path):
        root = tmp_path / "tasks"
        mgr = TaskManager(root, make_task_policy(), render=False)
        mgr.finish(mgr.create("demo", "k"))
        data = json.loads((root / "index.json").read_text(encoding="utf-8"))
        assert data["tasks"] == []

    def test_product_path_does_not_create(self, mgr):
        t = mgr.create("export", "k")
        assert not t.product_path().exists()
        assert not t.product_path("sub").exists()


class TestProductLifecycle:
    @staticmethod
    def _export(mgr: TaskManager, key: str, size: int = 1, **kw) -> Task:
        task = mgr.create("export", key, **kw)
        p = task.product_dir() / "a.bin"
        p.write_bytes(b"x" * size)
        task.add_file("a.bin", p)
        mgr.finish(task)
        return task

    def test_product_ttl_removes_dir_and_metadata(self, tmp_path):
        mgr = TaskManager(tmp_path / "tasks", make_task_policy(), render=False)
        task = self._export(mgr, "k")
        task.finished_wall = time.time() - mgr.policy.product_ttl - 1
        assert mgr.cleanup() == 1
        assert mgr.get("export", "k") is None
        assert not (mgr.root / "product" / "export" / task.id).exists()

    def test_web_ttl_and_access_refresh(self, tmp_path):
        mgr = TaskManager(tmp_path / "tasks",
                          _policy(web_product_ttl=10.0), render=False)
        task = self._export(mgr, "web", web=True)
        task.finished_wall = time.time() - 20
        task.touch_product()               # 访问续期：仍保留
        mgr.cleanup()
        assert mgr.get("export", "web") is task

        task.last_access_wall = time.time() - 20
        assert mgr.cleanup() == 1          # 长时间不访问：回收
        assert mgr.get("export", "web") is None

    def test_size_cap_evicts_oldest(self, tmp_path):
        mgr = TaskManager(tmp_path / "tasks",
                          _policy(product_max_size=10), render=False)
        old = self._export(mgr, "old", size=8)
        old.finished_wall = time.time() - 10
        new = self._export(mgr, "new", size=8)
        assert mgr.cleanup() == 1
        assert mgr.get("export", "old") is None
        assert mgr.get("export", "new") is new
        assert not (mgr.root / "product" / "export" / old.id).exists()

    def test_orphan_product_old_removed_fresh_kept(self, tmp_path):
        root = tmp_path / "tasks"
        mgr = TaskManager(root, make_task_policy(), render=False)
        old = root / "product" / "export" / "old"
        old.mkdir(parents=True)
        (old / "a.bin").write_bytes(b"x")
        cutoff = max(mgr.policy.product_ttl, mgr.policy.orphan_grace) + 10
        stamp = time.time() - cutoff
        os.utime(old, (stamp, stamp))
        fresh = root / "product" / "export" / "fresh"
        fresh.mkdir(parents=True)

        mgr.cleanup(force_sweep=True)
        assert not old.exists()
        assert fresh.exists()


class TestToken:
    def test_derive_and_revoke(self, mgr, app_env, root_token):
        app_env()

        sec = Session.current().get[SecurityComponent]()
        t = mgr.create("demo", "k", token=root_token)
        tok = t.derive_token(["get://assets/**"], ttl=60)
        assert tok is not None
        assert sec.lookup(tok) is not None

        mgr.finish(t)
        assert sec.lookup(tok) is None

    def test_no_owner_returns_none(self, mgr):
        t = mgr.create("demo", "k")
        assert t.derive_token(["get://assets/**"]) is None

    def test_derive_token_warns_when_permissions_clipped(self, mgr, root_token,
                                                         caplog):
        sec = Session.current().get[SecurityComponent]()
        parent = sec.derive(root_token, ["get://assets/**"],
                            kind=TokenKind.EPHEMERAL, name=None, ttl=60,
                            note="test:clip")
        t = mgr.create("demo", "clip", token=parent)
        with caplog.at_level(logging.WARNING, logger="reader.tasks"):
            tok = t.derive_token(
                ["get://assets/**", "open://assets/cache/**"], ttl=60)
        assert tok is not None
        assert any("跳过未授权权限" in r.getMessage()
                   and "open://assets/cache/**" in r.getMessage()
                   for r in caplog.records)


def test_task_root_layout(tmp_path):
    mgr = TaskManager(tmp_path / "tasks", make_task_policy(), render=False)
    p = mgr.task_root("temp", "demo", "abc")
    assert p.parts[-3:] == ("temp", "demo", "abc")
    with pytest.raises(ValueError):
        mgr.task_root("bogus", "demo", "abc")
