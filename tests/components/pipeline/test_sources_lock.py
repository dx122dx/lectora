# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""sources-lock：宽容读取、原子写回、到期判定各分支、成功/失败记录。

关注点：状态表自身出问题只降级为「无记录」，不抛给调用方；``interval`` /
``minimal_interval`` 的 0 表示不限制；版本变化会重置连续失败计数。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from lectora.components.catalog import UpdatePolicy
from lectora.components.pipeline.sources_lock import (LockEntry, is_due, load, parse_time,
                                       record, save)

NOW = datetime(2026, 11, 1, 12, 0, 0, tzinfo=timezone.utc)


def _ago(seconds: float) -> str:
    return (NOW - timedelta(seconds=seconds)).isoformat(timespec="seconds")


def _entry(*, version: int = 1, success_ago: float | None = 60,
           attempt_ago: float | None = 60, succeeded: bool = True,
           failures: int = 0) -> LockEntry:
    entry: LockEntry = {"failures": failures}
    if attempt_ago is not None:
        entry["last_attempt"] = {"version": version,
                                 "time": _ago(attempt_ago),
                                 "succeeded": succeeded}
    if success_ago is not None:
        entry["last_success"] = {"version": version,
                                 "time": _ago(success_ago),
                                 "succeeded": True}
    return entry


# --------------------------------------------------------------------------- #
# 读写
# --------------------------------------------------------------------------- #

def test_load_missing_returns_empty(tmp_path):
    assert load(tmp_path / "lock" / "sources-lock.json") == {}


def test_load_tolerates_broken_json(tmp_path):
    p = tmp_path / "sources-lock.json"
    p.write_text("{ not json", encoding="utf-8")
    assert load(p) == {}


def test_load_skips_non_object_entries(tmp_path):
    p = tmp_path / "sources-lock.json"
    p.write_text(json.dumps({"a": 1, "b": {"failures": 2}}), encoding="utf-8")
    assert load(p) == {"b": {"failures": 2}}


def test_save_roundtrip(tmp_path):
    p = tmp_path / "lock" / "sources-lock.json"
    table: dict[str, LockEntry] = {"builtin:a": {"failures": 1}}
    save(p, table)
    assert json.loads(p.read_text(encoding="utf-8")) == table
    assert load(p) == table


def test_parse_time_naive_is_utc():
    assert parse_time("2026-11-01T12:00:00") == NOW
    assert parse_time("nope") is None
    assert parse_time(None) is None


# --------------------------------------------------------------------------- #
# 到期判定
# --------------------------------------------------------------------------- #

def test_no_record_is_due():
    assert is_due(1, UpdatePolicy(), None, now=NOW) is True
    assert is_due(1, UpdatePolicy(), {}, now=NOW) is True


def test_zero_interval_means_always_due():
    entry = _entry(version=1, success_ago=1)
    assert is_due(1, UpdatePolicy(interval=0), entry, now=NOW) is True


def test_interval_not_reached():
    entry = _entry(version=1, success_ago=100)
    policy = UpdatePolicy(interval=3600)
    assert is_due(1, policy, entry, now=NOW) is False


def test_interval_reached():
    entry = _entry(version=1, success_ago=3600)
    assert is_due(1, UpdatePolicy(interval=3600), entry, now=NOW) is True


def test_version_change_is_due_even_without_interval():
    entry = _entry(version=1, success_ago=1)
    assert is_due(2, UpdatePolicy(interval=86400), entry, now=NOW) is True


def test_minimal_interval_blocks_even_when_version_changed():
    entry = _entry(version=1, success_ago=9999, attempt_ago=10,
                   succeeded=False, failures=1)
    policy = UpdatePolicy(minimal_interval=60)
    assert is_due(2, policy, entry, now=NOW) is False


def test_minimal_interval_passes():
    entry = _entry(version=1, success_ago=9999, attempt_ago=61, succeeded=False,
                   failures=1)
    policy = UpdatePolicy(minimal_interval=60)
    assert is_due(2, policy, entry, now=NOW) is True


def test_max_failures_skips_until_version_changes():
    entry = _entry(version=1, success_ago=9999, attempt_ago=9999,
                   succeeded=False, failures=3)
    policy = UpdatePolicy(max_failures=3)
    assert is_due(1, policy, entry, now=NOW) is False
    assert is_due(2, policy, entry, now=NOW) is True      # 版本变了


def test_broken_time_counts_as_due():
    entry: LockEntry = {"last_success": {"version": 1, "time": "nope",
                                         "succeeded": True}}
    assert is_due(1, UpdatePolicy(interval=3600), entry, now=NOW) is True


# --------------------------------------------------------------------------- #
# 记录
# --------------------------------------------------------------------------- #

def test_record_success_resets_failures():
    table: dict[str, LockEntry] = {
        "builtin:a": _entry(failures=2, attempt_ago=10, succeeded=False)}
    record(table, "builtin:a", 1, True, now=NOW)
    entry = table["builtin:a"]
    success = entry.get("last_success")
    attempt = entry.get("last_attempt")
    assert entry.get("failures") == 0
    assert success is not None
    assert success["time"] == NOW.isoformat(timespec="seconds")
    assert attempt is not None and attempt["succeeded"] is True


def test_record_failure_increments():
    table: dict[str, LockEntry] = {}
    record(table, "builtin:a", 1, False, now=NOW)
    record(table, "builtin:a", 1, False, now=NOW)
    assert table["builtin:a"].get("failures") == 2
    assert "last_success" not in table["builtin:a"]


def test_record_version_change_resets_failures():
    table: dict[str, LockEntry] = {
        "builtin:a": _entry(version=1, failures=5, succeeded=False,
                            success_ago=9999, attempt_ago=9999)}
    record(table, "builtin:a", 2, False, now=NOW)
    assert table["builtin:a"].get("failures") == 1


def test_record_keeps_last_success_on_failure():
    table: dict[str, LockEntry] = {"builtin:a": _entry(version=1, failures=0)}
    record(table, "builtin:a", 1, False, now=NOW)
    success = table["builtin:a"].get("last_success")
    assert success is not None and success["succeeded"] is True


@pytest.mark.parametrize("payload", ["[]", "{}", "null"])
def test_load_accepts_odd_shapes(tmp_path, payload):
    p = tmp_path / "sources-lock.json"
    p.write_text(payload, encoding="utf-8")
    assert load(p) == {}
