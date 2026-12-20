# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""config_io：读写 / 合并 / 加载优先级。"""
from __future__ import annotations

from pathlib import Path

import pytest

from lectora.components.config import ConfigError, load_config
from lectora.components.config.schema import schema
from lectora.utils.json import deep_merge, read_json, write_json_atomic

# --------------------------------------------------------------------------- #
# deep_merge
# --------------------------------------------------------------------------- #

class TestDeepMerge:

    def test_simple_override(self):
        assert deep_merge({"a": 1}, {"a": 2}) == {"a": 2}

    def test_add_new_key(self):
        assert deep_merge({"a": 1}, {"b": 2}) == {"a": 1, "b": 2}

    def test_nested_merge(self):
        assert deep_merge(
            {"a": {"x": 1}}, {"a": {"y": 2}},
        ) == {"a": {"x": 1, "y": 2}}

    def test_nested_override(self):
        assert deep_merge(
            {"a": {"x": 1}}, {"a": {"x": 2}},
        ) == {"a": {"x": 2}}

    def test_list_replaced(self):
        assert deep_merge(
            {"a": [1, 2]}, {"a": [3]},
        ) == {"a": [3]}

    def test_scalar_to_dict_replaced(self):
        assert deep_merge(
            {"a": "str"}, {"a": {"nested": True}},
        ) == {"a": {"nested": True}}

    def test_dict_to_scalar_replaced(self):
        assert deep_merge(
            {"a": {"x": 1}}, {"a": "str"},
        ) == {"a": "str"}

    def test_does_not_mutate_inputs(self):
        base = {"a": {"x": 1}}
        patch = {"a": {"y": 2}}
        merged = deep_merge(base, patch)

        # 输入未被污染
        assert "y" not in base["a"]
        assert "x" not in patch["a"]
        # 结果包含两者
        assert merged == {"a": {"x": 1, "y": 2}}

    def test_empty_base(self):
        assert deep_merge({}, {"a": 1}) == {"a": 1}

    def test_empty_patch(self):
        assert deep_merge({"a": 1}, {}) == {"a": 1}

    def test_both_empty(self):
        assert deep_merge({}, {}) == {}

    def test_deep_nesting(self):
        base = {"a": {"b": {"c": {"d": 1}}}}
        patch = {"a": {"b": {"c": {"e": 2}}}}
        assert deep_merge(base, patch) == {
            "a": {"b": {"c": {"d": 1, "e": 2}}}
        }


# --------------------------------------------------------------------------- #
# read_json
# --------------------------------------------------------------------------- #

class TestReadJson:

    def test_basic(self, tmp_path: Path):
        p = tmp_path / "x.json"
        p.write_text('{"a": 1}', encoding="utf-8")
        assert read_json(p) == {"a": 1}

    def test_bom(self, tmp_path: Path):
        p = tmp_path / "x.json"
        p.write_bytes(b"\xef\xbb\xbf" + b'{"a": 1}')
        assert read_json(p) == {"a": 1}

    def test_empty_returns_empty_dict(self, tmp_path: Path):
        p = tmp_path / "x.json"
        p.write_bytes(b"")
        assert read_json(p) == {}

    def test_invalid_json_raises(self, tmp_path: Path):
        p = tmp_path / "x.json"
        p.write_text("{not json", encoding="utf-8")
        with pytest.raises(ConfigError) as ei:
            read_json(p)
        assert "不是合法的 JSON" in str(ei.value)

    def test_non_dict_top_raises(self, tmp_path: Path):
        p = tmp_path / "x.json"
        p.write_text("[1, 2]", encoding="utf-8")
        with pytest.raises(ConfigError) as ei:
            read_json(p)
        assert "顶层必须是对象" in str(ei.value)

    def test_missing_file_raises(self, tmp_path: Path):
        p = tmp_path / "nope.json"
        with pytest.raises(ConfigError):
            read_json(p)

    def test_error_carries_path(self, tmp_path: Path):
        p = tmp_path / "x.json"
        p.write_text("{bad", encoding="utf-8")
        with pytest.raises(ConfigError) as ei:
            read_json(p)
        assert ei.value.path == p

    def test_accepts_str_path(self, tmp_path: Path):
        p = tmp_path / "x.json"
        p.write_text('{"a": 1}', encoding="utf-8")
        assert read_json(str(p)) == {"a": 1}


# --------------------------------------------------------------------------- #
# write_json_atomic
# --------------------------------------------------------------------------- #

class TestWriteJsonAtomic:

    def test_roundtrip(self, tmp_path: Path):
        p = tmp_path / "x.json"
        data = {"a": 1, "nested": {"b": [1, 2]}, "unicode": "中文"}
        write_json_atomic(p, data)
        assert read_json(p) == data

    def test_creates_parent_dirs(self, tmp_path: Path):
        p = tmp_path / "sub" / "deep" / "x.json"
        write_json_atomic(p, {"a": 1})
        assert p.is_file()

    def test_overwrite(self, tmp_path: Path):
        p = tmp_path / "x.json"
        p.write_text('{"old": true}', encoding="utf-8")
        write_json_atomic(p, {"new": True})
        assert read_json(p) == {"new": True}

    def test_no_tmp_leftover(self, tmp_path: Path):
        p = tmp_path / "x.json"
        write_json_atomic(p, {"a": 1})
        leftovers = [f for f in tmp_path.iterdir()
                     if f.suffix == ".tmp"]
        assert leftovers == []

    def test_utf8_no_ensure_ascii(self, tmp_path: Path):
        p = tmp_path / "x.json"
        write_json_atomic(p, {"unicode": "中文"})
        text = p.read_text(encoding="utf-8")
        assert "中文" in text
        assert "\\u" not in text

    def test_indent_and_newline(self, tmp_path: Path):
        p = tmp_path / "x.json"
        write_json_atomic(p, {"a": 1})
        text = p.read_text(encoding="utf-8")
        # indent=2 → 有缩进
        assert '\n  "a": 1' in text
        # 结尾有换行
        assert text.endswith("\n")

    def test_accepts_str_path(self, tmp_path: Path):
        p = tmp_path / "x.json"
        write_json_atomic(str(p), {"a": 1})
        assert read_json(p) == {"a": 1}


# --------------------------------------------------------------------------- #
# load_config
# --------------------------------------------------------------------------- #

class TestLoadConfig:

    def test_nothing_returns_empty(self, tmp_path: Path):
        assert load_config(data_dir=tmp_path) == {}

    def test_no_data_dir_returns_empty(self):
        assert load_config() == {}

    def test_data_config_only(self, tmp_path: Path):
        (tmp_path / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        assert load_config(data_dir=tmp_path) == {
            "log": {"level": "DEBUG"},
        }

    def test_config_file_replaces_data_config(self, tmp_path: Path):
        (tmp_path / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg_file = tmp_path / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "WARNING"}}', encoding="utf-8")

        result = load_config(
            data_dir=tmp_path, config_file=cfg_file)
        assert result == {"log": {"level": "WARNING"}}

    def test_config_file_ignores_data_config_extra_keys(
            self, tmp_path: Path):
        # data/config.json 有额外 key；-Dconfig.file 存在时应被完全忽略
        (tmp_path / "config.json").write_text(
            '{"extra": "should-be-ignored"}', encoding="utf-8")
        cfg_file = tmp_path / "custom.json"
        cfg_file.write_text('{"a": 1}', encoding="utf-8")

        result = load_config(
            data_dir=tmp_path, config_file=cfg_file)
        assert result == {"a": 1}
        assert "extra" not in result

    def test_config_file_only_no_data_dir(self, tmp_path: Path):
        cfg_file = tmp_path / "custom.json"
        cfg_file.write_text('{"a": 1}', encoding="utf-8")
        assert load_config(config_file=cfg_file) == {"a": 1}

    def test_config_file_missing_raises(self, tmp_path: Path):
        cfg_file = tmp_path / "nope.json"
        with pytest.raises(ConfigError):
            load_config(config_file=cfg_file)


# --------------------------------------------------------------------------- #
# merge_overrides
# --------------------------------------------------------------------------- #

class TestMergeOverrides:
    """``-c`` 覆盖由 schema 合并（``load_config`` 只读文件）。"""

    def test_overrides_file_value(self):
        merged, problems = schema.merge_overrides(
            {"log": {"level": "DEBUG"}}, {"log.level": "ERROR"})
        assert merged == {"log": {"level": "ERROR"}}
        assert problems == []

    def test_adds_nested(self):
        merged, _ = schema.merge_overrides({}, {"plugin.trusted": "true"})
        assert merged == {"plugin": {"trusted": "true"}}

    def test_wins_over_file_content(self, tmp_path: Path):
        cfg_file = tmp_path / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")

        merged, _ = schema.merge_overrides(
            load_config(config_file=cfg_file), {"log.level": "ERROR"})
        assert merged == {"log": {"level": "ERROR"}}

    def test_returns_plain_dict(self):
        merged, _ = schema.merge_overrides({}, {"a.b.c": "1"})
        assert type(merged) is dict
        assert type(merged["a"]) is dict
        assert type(merged["a"]["b"]) is dict
        assert merged == {"a": {"b": {"c": "1"}}}

    def test_empty_overrides_no_effect(self):
        merged, _ = schema.merge_overrides({"a": 1}, {})
        assert merged == {"a": 1}

    def test_keeps_non_json_values(self, tmp_path: Path):
        """表里可能有 ``Path``：覆盖合并不能经 JSON 中转。"""
        merged, _ = schema.merge_overrides(
            {"root": tmp_path, "type": {"check": {"max-rate": "1"}}},
            {"type.check.max-rate": "2"})
        assert merged["root"] == tmp_path
        assert merged == {"root": tmp_path,
                          "type": {"check": {"max-rate": "2"}}}

    def test_broken_section_is_replaced(self):
        merged, problems = schema.merge_overrides(
            {"plugin": "sb"}, {"plugin.enabled": "false"})
        assert merged == {"plugin": {"enabled": "false"}}
        assert [p.path for p in problems] == ["plugin"]