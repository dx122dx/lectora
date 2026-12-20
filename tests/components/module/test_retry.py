# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``module.policy`` 的重试策略 + ``pipeline.executor`` 的唯一执行器 ``retry_call``。"""
from __future__ import annotations

import pytest

from lectora.components.module.policy import RetryPolicy
from lectora.components.pipeline.executor import retry_call


def _policy(max_times: int = 3, delay: float = 0.0) -> RetryPolicy:
    return RetryPolicy(max_times=max_times, delay=delay)


class TestRetryPolicy:
    def test_max_attempts_floor(self):
        assert _policy(max_times=0).max_attempts() == 1

    def test_delay_for_never_negative(self):
        assert _policy(delay=-1).delay_for(1) == 0.0


class TestRetryCall:
    def test_success_first_try(self):
        calls: list[int] = []
        assert retry_call(_policy(), lambda: calls.append(1) or "ok") == "ok"
        assert calls == [1]

    def test_retry_until_success(self):
        state = {"n": 0}

        def fn() -> str:
            state["n"] += 1
            if state["n"] < 3:
                raise OSError("boom")
            return "ok"

        assert retry_call(_policy(), fn) == "ok"
        assert state["n"] == 3

    def test_exhausted_raises_original(self):
        def fn():
            raise OSError("boom")

        with pytest.raises(OSError, match="boom"):
            retry_call(_policy(), fn)

    def test_keyboard_interrupt_never_retried(self):
        state = {"n": 0}

        def fn():
            state["n"] += 1
            raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            retry_call(_policy(), fn)
        assert state["n"] == 1

    def test_on_error_called_even_when_not_retryable(self):
        seen: list[str] = []

        def fn():
            raise ValueError("nope")

        with pytest.raises(ValueError):
            retry_call(_policy(), fn, retry_on=(OSError,),
                       on_error=lambda e: seen.append(type(e).__name__))
        assert seen == ["ValueError"]

    def test_on_error_called_on_every_failure(self):
        seen: list[str] = []

        def fn():
            raise OSError("x")

        with pytest.raises(OSError):
            retry_call(_policy(), fn, on_error=lambda e: seen.append("e"))
        assert seen == ["e", "e", "e"]

    def test_on_retry_receives_attempt_and_delay(self):
        state = {"n": 0}
        events: list[tuple[int, float]] = []

        def fn() -> int:
            state["n"] += 1
            if state["n"] < 2:
                raise OSError("x")
            return 1

        got = retry_call(_policy(delay=0.5), fn,
                         on_retry=lambda i, e, w: events.append((i, w)))
        assert got == 1
        assert events == [(1, 0.5)]

    def test_retry_on_filters_other_exceptions(self):
        """不在 retry_on 里的异常立即抛出，不消耗重试次数。"""
        state = {"n": 0}

        def fn():
            state["n"] += 1
            raise KeyError("other")

        with pytest.raises(KeyError):
            retry_call(_policy(), fn, retry_on=(OSError,))
        assert state["n"] == 1
