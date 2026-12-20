# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""边界校验与节流的行为契约。"""
import logging
from typing import Any, TypedDict

import pytest

from lectora import typecheck as tc


def _configure(**kw: Any) -> None:
    cfg: dict[str, Any] = dict(check_rate=-1, strict=False,
                               bucket_capacity=1024, bucket_ttl=300,
                               report_interval=60)
    cfg.update(kw)
    tc.apply_config(**cfg)


@pytest.fixture(autouse=True)
def _reset():
    tc.reset()
    yield
    tc.reset()


class Fm(TypedDict):
    title: str


# ---- is_meta / meta_errors（已知键宽容，未知键放行）----------------------

def test_is_meta_default_dict_pass_through():
    assert tc.is_meta({}) is True
    assert tc.is_meta({"a": 1}) is True
    assert tc.is_meta(123) is False


def test_is_meta_known_keys_tolerant():
    fm = {"title": "x", "author": "y", "custom": 1}
    assert tc.is_meta(fm, dict) is True
    assert tc.is_meta(fm, Fm) is True


def test_is_meta_rejects_type_error():
    assert tc.is_meta({"title": 123}, Fm) is False
    assert tc.meta_errors({"title": 123}, Fm) == [
        "键 'title' 期望 str，实际 int"]


def test_is_meta_required_missing():
    assert tc.is_meta({}, Fm) is False
    assert any("title" in e for e in tc.meta_errors({}, Fm))


# ---- check_in / check_out / check_meta ------------------------------------

def test_check_in_valid_returns_value():
    v = {"title": "x"}
    assert tc.check_in(v, dict) is v


def test_check_in_invalid_passthrough_and_warns(caplog):
    bad = {"title": 123}
    with caplog.at_level(logging.WARNING, logger="reader.typecheck"):
        out = tc.check_in(bad, Fm, where="doc")
    assert out is bad
    assert any("[mismatch] in:doc" in r.message for r in caplog.records)


def test_check_in_strict_raises():
    _configure(strict=True)
    with pytest.raises(Exception):
        tc.check_in({"title": 123}, Fm, where="doc")


def test_disabled_skips_validation_silently(caplog):
    _configure(check_rate=0)
    bad = {"title": 123}
    with caplog.at_level(logging.WARNING, logger="reader.typecheck"):
        assert tc.check_in(bad, Fm, where="doc") is bad
        assert tc.check_meta(bad, Fm, where="doc") is bad
    assert not [r for r in caplog.records if "[mismatch]" in r.message]
    assert tc.throttle_stats() == {}


def test_check_meta_tolerates_unknown_keys():
    doc = {"title": "a", "extra": 1}
    assert tc.check_meta(doc, Fm, where="doc") is doc


def test_check_meta_records_mismatch(caplog):
    with caplog.at_level(logging.WARNING, logger="reader.typecheck"):
        tc.check_meta({"title": 123}, Fm, where="doc")
    assert any("in:doc" in r.message for r in caplog.records)


# ---- 节流 -----------------------------------------------------------------

def test_first_call_passes_then_skips(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(tc, "_now", lambda: clock[0])
    _configure(check_rate=1)

    assert tc.check_in(1, int, where="a") == 1
    clock[0] = 0.1
    assert tc.check_in(1, int, where="a") == 1
    assert tc.throttle_stats() == {"a": 1}


def test_each_where_has_its_own_budget(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(tc, "_now", lambda: clock[0])
    _configure(check_rate=1)

    tc.check_in(1, int, where="a")
    tc.check_in(1, int, where="a")
    tc.check_in(1, int, where="b")
    assert tc.throttle_stats() == {"a": 1}


def test_where_key_is_normalised(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(tc, "_now", lambda: clock[0])
    _configure(check_rate=1)

    tc.check_in(1, int, where="formats/one")
    tc.check_in(1, int, where="formats/two")
    assert tc.throttle_stats() == {"formats": 1}


def test_report_after_interval_and_clear(monkeypatch, caplog):
    clock = [0.0]
    monkeypatch.setattr(tc, "_now", lambda: clock[0])
    _configure(check_rate=1, report_interval=10)

    tc.check_in(1, int, where="a")          # 建桶 + 记起点，不打印
    clock[0] = 0.1
    tc.check_in(1, int, where="a")          # 令牌不足 → 跳过，计数 1
    assert tc.throttle_stats() == {"a": 1}

    clock[0] = 11.0
    with caplog.at_level(logging.INFO, logger="reader.typecheck"):
        tc.check_in(1, int, where="a")      # 到点：允许 + 汇总
    assert any("节流跳过 1 次" in r.message for r in caplog.records)
    assert tc.throttle_stats() == {}


def test_report_not_printed_when_no_skip(monkeypatch, caplog):
    clock = [0.0]
    monkeypatch.setattr(tc, "_now", lambda: clock[0])
    _configure(check_rate=100, report_interval=10)
    tc.check_in(1, int, where="a")
    clock[0] = 100.0
    with caplog.at_level(logging.INFO, logger="reader.typecheck"):
        tc.check_in(1, int, where="a")
    assert not [r for r in caplog.records if "节流跳过" in r.message]


def test_bucket_ttl_evicts_cold_bucket(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(tc, "_now", lambda: clock[0])
    _configure(check_rate=1, bucket_capacity=1, bucket_ttl=10)

    tc.check_in(1, int, where="a")
    clock[0] = 20.0
    tc.check_in(1, int, where="b")

    assert "a" not in tc._buckets
    assert "b" in tc._buckets


def test_bucket_capacity_evicts_oldest(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(tc, "_now", lambda: clock[0])
    _configure(check_rate=1, bucket_capacity=1, bucket_ttl=100000)

    tc.check_in(1, int, where="a")
    clock[0] = 1.0
    tc.check_in(1, int, where="b")

    assert "a" not in tc._buckets
    assert "b" in tc._buckets


def test_apply_config_resets_throttle_state(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(tc, "_now", lambda: clock[0])
    _configure(check_rate=1)
    tc.check_in(1, int, where="a")
    tc.check_in(1, int, where="a")
    assert tc.throttle_stats() == {"a": 1}

    _configure(check_rate=1)
    assert tc.throttle_stats() == {}
