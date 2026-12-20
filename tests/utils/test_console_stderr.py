# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``capture_foreign_stderr``：接管 C 层直接写进 fd 2 的输出。

GTK/GIO 用 C 层的 ``fprintf(stderr, …)`` 打 ``GLib-GIO-WARNING``，绕过
Python 与 rich —— 进度条 / 日志的排版会被撕开。这个窗口期把 fd 2 接到管道，
噪声丢弃、其余转发，退出时还原。
"""
from __future__ import annotations

import os
import time

import pytest

from lectora.utils import console as _c

NOISE = (b"(process:1): GLib-GIO-WARNING **: 11:22:33.444: Unexpectedly, UWP "
         b"app `X' (AUMId `Y') supports 29 extensions but has no verbs\n")


def _wait(pred, timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


@pytest.mark.skipif(os.name != "nt", reason="Windows 专属（C 层 stderr）")
class TestCaptureForeignStderr:

    def test_noise_dropped_rest_forwarded(self):
        kept: list[str] = []
        with _c.capture_foreign_stderr(on_line=kept.append) as seen:
            os.write(2, NOISE)
            os.write(2, b"real message from C\n")
            assert _wait(lambda: len(kept) >= 1)
        assert kept == ["real message from C"]
        assert seen == kept                       # 上下文里也能看到留了什么

    def test_default_forwards_to_real_stderr(self, capfd):
        """不传 ``on_line``：留下来的行写回真实 stderr（不丢东西）。"""
        with _c.capture_foreign_stderr():
            os.write(2, NOISE)
            os.write(2, b"kept line\n")
            assert _wait(lambda: True)
        time.sleep(0.3)
        out, err = capfd.readouterr()
        assert "GLib-GIO-WARNING" not in err      # 噪声没了
        assert "kept line" in err                 # 真消息还在

    def test_fd2_restored_after_exit(self):
        """退出后 fd 2 必须还原（否则后续 stderr 全被吞）。"""
        with _c.capture_foreign_stderr(on_line=lambda _l: None):
            pass
        os.write(2, b"after restore\n")

    def test_extra_drop_marker(self):
        kept: list[str] = []
        with _c.capture_foreign_stderr(drop=("MY-NOISE",),
                                       on_line=kept.append):
            os.write(2, b"MY-NOISE hello\n")
            os.write(2, b"other\n")
            assert _wait(lambda: len(kept) >= 1)
        assert kept == ["other"]

    def test_logs_on_stdout_are_untouched(self, capfd):
        """日志走 stdout：接管 stderr 不影响它们。"""
        _c.get_output_console().print("log line")
        with _c.capture_foreign_stderr(on_line=lambda _l: None):
            _c.get_output_console().print("log line inside")
        out, _err = capfd.readouterr()
        assert "log line inside" in out
