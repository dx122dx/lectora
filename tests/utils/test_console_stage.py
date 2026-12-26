# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``Stage`` / ``ScopedSink``：contextmanager 进度轨的生命周期、节流与嵌套。

不依赖 rich：用一个录制 sink 收集 ``Progress`` 事件，断言 phase/depth/done。
"""
from __future__ import annotations

import pytest

from lectora.utils.console import (Progress, ScopedSink, Stage, resolve_mode,
                                   stage)


class _Rec:
    def __init__(self) -> None:
        self.events: list[Progress] = []

    def __call__(self, p: Progress) -> None:
        self.events.append(p)

    @property
    def heads(self) -> list[tuple[str, int]]:
        return [(p.phase, p.depth) for p in self.events]

    def last(self) -> Progress:
        return self.events[-1]


class TestResolveMode:
    def test_explicit_mode_overrides_auto(self):
        counted = Progress(phase="download", done=3, total=4,
                           bytes_done=1024, bytes_total=4096, mode="count")
        assert resolve_mode(counted) == "count"
        assert (counted.percent(), counted.is_final()) == (0.75, False)
        sized = Progress(phase="download", done=3, total=4,
                         bytes_done=1024, bytes_total=4096, mode="bytes")
        assert resolve_mode(sized) == "bytes"
        assert (sized.percent(), sized.is_final()) == (0.25, False)
        assert sized.percent() != counted.percent()

    def test_auto_count_priority(self):
        assert resolve_mode(Progress(phase="download", done=1, total=4,
                                     bytes_done=1024)) == "count"
        assert resolve_mode(Progress(phase="download",
                                     bytes_done=1024,
                                     bytes_total=4096)) == "bytes"
        assert resolve_mode(Progress(phase="download")) == "count"


class TestStageLifecycle:
    def test_enter_emits_first_frame(self):
        rec = _Rec()
        with stage(rec, "总体", total=3):
            pass
        first = rec.events[0]
        assert (first.phase, first.depth, first.done, first.total) == \
            ("progress", 0, 0, 3)
        assert first.title == "总体"

    def test_exit_closes_lane(self):
        rec = _Rec()
        with stage(rec, "总体", total=2) as st:
            st.update(done=1)
        assert rec.heads[-2:] == [("progress", 0), ("done", 0)]
        assert rec.events[-2].done == 1

    def test_advance_reaches_total_forced(self):
        rec = _Rec()
        with stage(rec, "总体", total=2, tick=0) as st:
            st.advance()
            st.advance()
        done = [p.done for p in rec.events if p.phase == "progress"]
        assert done[-1] == 2

    def test_throttle_keeps_latest_state(self):
        rec = _Rec()
        with stage(rec, "总体", total=4, tick=60) as st:
            st.update(done=1)
            st.update(done=2)
        # 进入一帧 + 退出强制一帧，中间更新被节流吞掉但状态是最新的
        frames = [p for p in rec.events if p.phase == "progress"]
        assert len(frames) == 2
        assert frames[-1].done == 2

    def test_exception_still_closes_lane(self):
        rec = _Rec()
        with pytest.raises(RuntimeError):
            with stage(rec, "总体", total=1):
                raise RuntimeError("boom")
        assert rec.heads[-1] == ("done", 0)

    def test_on_bytes_only_touches_bytes(self):
        rec = _Rec()
        with stage(rec, "单包", bytes_total=0, tick=0) as st:
            st.on_bytes(123)
        assert rec.events[-2].bytes_done == 123
        assert rec.events[-2].done == 0

    def test_mode_and_show_eta_pass_through(self):
        from lectora.utils.console import resolve_mode

        rec = _Rec()
        with stage(rec, "下载", bytes_total=4096, mode="bytes",
                   show_eta=False, tick=0) as st:
            st.on_bytes(1024)
        p = rec.events[-2]
        assert (p.mode, p.show_eta) == ("bytes", False)
        assert resolve_mode(p) == "bytes"
        assert (p.percent(), p.is_final()) == (0.25, False)


class TestStageNesting:
    def test_child_is_one_level_up(self):
        rec = _Rec()
        with stage(rec, "总体", total=1) as st:
            with st.child("单包", tick=0) as item:
                item.on_bytes(10)
        frames = [(p.phase, p.depth) for p in rec.events]
        assert ("progress", 1) in frames
        assert frames[-1] == ("done", 0)

    def test_child_done_only_closes_child(self):
        rec = _Rec()
        with stage(rec, "总体", total=1) as st:
            with st.child("单包", tick=0):
                pass
        child_done = [i for i, p in enumerate(rec.events)
                      if p.phase == "done" and p.depth == 1]
        main_done = [i for i, p in enumerate(rec.events)
                     if p.phase == "done" and p.depth == 0]
        assert child_done and main_done
        assert child_done[0] < main_done[0]

    def test_sub_sink_lifts_manual_progress(self):
        rec = _Rec()
        with stage(rec, "总体") as st:
            st.sub_sink()(Progress(phase="download", done=1, total=1))
        lifted = rec.events[1]
        assert (lifted.phase, lifted.depth, lifted.done) == ("download", 1, 1)

    def test_stage_on_scoped_sink_uses_its_depth(self):
        rec = _Rec()
        with stage(ScopedSink(rec, 2), "细节", total=1, tick=0):
            pass
        assert rec.events[0].depth == 2
        assert rec.events[-1].depth == 2

    def test_sink_property_stays_on_same_layer(self):
        rec = _Rec()
        with stage(rec, "总体", total=1) as st:
            st.sink(Progress(phase="download", done=1, total=1))
        assert [p.depth for p in rec.events if p.phase == "download"] == [0]

    def test_nested_child_two_levels(self):
        rec = _Rec()
        with stage(rec, "A", total=1) as a:
            with a.child("B", tick=0) as b:
                with b.child("C", tick=0):
                    pass
        depths = {p.depth for p in rec.events}
        assert depths == {0, 1, 2}


class TestScopedSink:
    def test_shifts_depth(self):
        rec = _Rec()
        ScopedSink(rec, 3)(Progress(phase="download", bytes_done=1))
        assert rec.events[0].depth == 3

    def test_keeps_relative_depth(self):
        rec = _Rec()
        ScopedSink(rec, 1)(Progress(phase="download", depth=1))
        assert rec.events[0].depth == 2
