# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``module.policy`` 的策略对象 + ``pipeline.executor`` 的唯一执行器 ``pmap``。"""
from __future__ import annotations

import threading
import time

from lectora.components.module.policy import (MODES, ParallelPolicy, parallel_from_dict,
                               parallel_resolve)
from lectora.components.pipeline.executor import pmap


class TestParallelPolicy:
    def test_defaults(self):
        p = ParallelPolicy(mode="serial")
        assert (p.mode, p.workers, p.exclusive) == ("serial", 4, False)
        assert p.errors() == []

    def test_exclusive_is_orthogonal_to_mode(self):
        p = ParallelPolicy(mode="raw", exclusive=True)
        assert p.is_raw() and p.exclusive
        assert p.errors() == []

    def test_mode_helpers(self):
        assert MODES == ("raw", "serial", "parallel")
        assert ParallelPolicy(mode="raw").is_raw()
        assert not ParallelPolicy(mode="serial").is_raw()
        assert ParallelPolicy(mode="parallel").is_parallel()

    def test_worker_cap_takes_lower_layer(self):
        assert ParallelPolicy(mode="serial", workers=4).worker_cap(2) == 2
        assert ParallelPolicy(mode="serial", workers=2).worker_cap(8) == 2

    def test_worker_cap_zero_means_unlimited(self):
        assert ParallelPolicy(mode="serial", workers=0).worker_cap(3) == 3
        assert ParallelPolicy(mode="serial", workers=5).worker_cap(0) == 5
        assert ParallelPolicy(mode="serial", workers=0).worker_cap(0) == 0
        assert ParallelPolicy(mode="serial", workers=-1).worker_cap(-2) == 0

    def test_errors_flags_bad_mode(self):
        assert ParallelPolicy(mode="self").errors()  # type: ignore[arg-type]

    def test_errors_flags_bad_workers(self):
        assert ParallelPolicy(mode="serial", workers=-1).errors()
        assert ParallelPolicy(mode="serial", workers="x").errors()  # type: ignore[arg-type]


class TestFromDict:
    def test_valid(self):
        assert parallel_from_dict({"mode": "parallel", "workers": 2}) \
            == ParallelPolicy(mode="parallel", workers=2)

    def test_missing_mode_is_invalid(self):
        """mode 必填：缺它就不构成一条合法覆盖，调用方回落到模块声明。"""
        for bad in ({}, {"workers": 3}, {"exclusive": True}):
            assert parallel_from_dict(bad) is None

    def test_numeric_string_workers(self):
        assert parallel_from_dict({"mode": "serial", "workers": "3"}) \
            == ParallelPolicy(mode="serial", workers=3)

    def test_exclusive_parsed(self):
        assert parallel_from_dict({"mode": "raw", "exclusive": True}) \
            == ParallelPolicy(mode="raw", exclusive=True)

    def test_invalid_returns_none(self):
        for bad in (None, "x", [], {"mode": "nope"}, {"workers": -1},
                    {"workers": "x"}, {"exclusive": "yes"}):
            assert parallel_from_dict(bad) is None


class TestResolve:
    def test_override_replaces_manifest_default(self):
        default = ParallelPolicy(mode="serial", workers=4)
        got = parallel_resolve(default, {"mode": "parallel", "workers": 1})
        assert (got.mode, got.workers) == ("parallel", 1)

    def test_invalid_override_falls_back(self):
        default = ParallelPolicy(mode="raw", workers=2)
        assert parallel_resolve(default, None) is default
        assert parallel_resolve(default, {"mode": "nope"}) is default


class TestPmap:
    def test_empty(self):
        assert pmap([], lambda x: x, workers=4) == []

    def test_serial_does_not_spawn_threads(self):
        seen: list[str] = []
        pmap([1, 2], lambda x: seen.append(threading.current_thread().name),
             workers=1)
        assert seen == [threading.current_thread().name] * 2

    def test_keeps_input_order(self):
        def fn(x: int) -> int:
            time.sleep(0.02 * (3 - x))       # 后到的先完成
            return x

        assert pmap([1, 2, 3], fn, workers=3) == [1, 2, 3]

    def test_exception_kept_at_position(self):
        def fn(x: int) -> int:
            if x == 2:
                raise RuntimeError("boom")
            return x

        for workers in (1, 3):
            got = pmap([1, 2, 3], fn, workers=workers)
            assert (got[0], got[2]) == (1, 3)
            assert isinstance(got[1], RuntimeError)

    def test_never_early_stops(self):
        ran: list[int] = []

        def fn(x: int) -> int:
            ran.append(x)
            if x == 1:
                raise RuntimeError("boom")
            return x

        pmap([1, 2, 3], fn, workers=1)
        assert sorted(ran) == [1, 2, 3]

    def test_worker_cap_limits_concurrency(self):
        state = {"live": 0, "peak": 0}
        lock = threading.Lock()

        def fn(x: int) -> int:
            with lock:
                state["live"] += 1
                state["peak"] = max(state["peak"], state["live"])
            time.sleep(0.05)
            with lock:
                state["live"] -= 1
            return x

        assert pmap(list(range(6)), fn, workers=2) == list(range(6))
        assert 2 <= state["peak"] <= 2
