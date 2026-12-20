# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``JsonFile`` 单元测试。"""
from __future__ import annotations

import json

import pytest

from lectora.utils.json_file import JsonFile


class TestLoad:
    def test_empty_when_file_missing(self, tmp_path):
        p = tmp_path / "constants.json"
        f = JsonFile.from_file(p)
        assert f.data == {}

    def test_loads_existing(self, tmp_path):
        p = tmp_path / "constants.json"
        p.write_text('{"image_bases": ["http://x/"]}', encoding="utf-8")
        f = JsonFile.from_file(p)
        assert f["image_bases"] == ["http://x/"]

    def test_empty_factory_does_not_read(self, tmp_path):
        p = tmp_path / "constants.json"
        p.write_text('{"x": 1}', encoding="utf-8")
        f = JsonFile.empty(p)
        assert f.data == {}


class TestAccess:
    def test_getitem_nested(self, tmp_path):
        p = tmp_path / "c.json"
        p.write_text('{"a": {"b": {"c": 42}}}', encoding="utf-8")
        f = JsonFile.from_file(p)
        assert f["a.b.c"] == 42

    def test_setitem_nested(self, tmp_path):
        p = tmp_path / "c.json"
        f = JsonFile.empty(p)
        f["a.b.c"] = 42
        assert f["a.b.c"] == 42
        assert f.data == {"a": {"b": {"c": 42}}}

    def test_contains(self, tmp_path):
        p = tmp_path / "c.json"
        p.write_text('{"a": {"b": 1}}', encoding="utf-8")
        f = JsonFile.from_file(p)
        assert "a.b" in f
        assert "a" in f
        assert "a.x" not in f
        assert "missing" not in f

    def test_get_default(self, tmp_path):
        p = tmp_path / "c.json"
        f = JsonFile.empty(p)
        assert f.get("missing") is None
        assert f.get("missing", 42) == 42
        f["a"] = 1
        assert f.get("a") == 1


class TestFlush:
    def test_flush_creates_file(self, tmp_path):
        p = tmp_path / "sub" / "constants.json"
        f = JsonFile.empty(p)
        f["x"] = 1
        f.flush()
        assert p.is_file()
        assert json.loads(p.read_text(encoding="utf-8")) == {"x": 1}

    def test_flush_round_trip(self, tmp_path):
        p = tmp_path / "c.json"
        f = JsonFile.from_file(p)
        f["image_bases"] = ["http://a/", "http://b/"]
        f.flush()
        f2 = JsonFile.from_file(p)
        assert f2["image_bases"] == ["http://a/", "http://b/"]

    def test_no_tmp_left(self, tmp_path):
        p = tmp_path / "c.json"
        f = JsonFile.empty(p)
        f["a"] = 1
        f.flush()
        assert list(tmp_path.glob("*.tmp")) == []
        assert list(tmp_path.glob(".*.tmp")) == []

    def test_flush_merges_with_existing(self, tmp_path):
        p = tmp_path / "c.json"
        p.write_text('{"old": 1}', encoding="utf-8")
        f = JsonFile.from_file(p)
        assert f["old"] == 1
        f["new"] = 2
        f.flush()
        assert json.loads(p.read_text(encoding="utf-8")) == \
            {"old": 1, "new": 2}


class TestIsolation:
    def test_two_instances_independent(self, tmp_path):
        p1 = tmp_path / "a.json"
        p2 = tmp_path / "b.json"
        f1 = JsonFile.empty(p1)
        f2 = JsonFile.empty(p2)
        f1["x"] = 1
        f2["x"] = 2
        f1.flush()
        f2.flush()
        assert json.loads(p1.read_text(encoding="utf-8")) == {"x": 1}
        assert json.loads(p2.read_text(encoding="utf-8")) == {"x": 2}