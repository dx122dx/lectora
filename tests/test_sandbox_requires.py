# -*- coding: utf-8 -*-
"""插件申请的模块树：并集合并、``src.*`` 锁定、清单解析与展示文本。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.core.config import ConfigError
from src.plugin.manifest import parse_manifest
from src.plugin.root import PluginRoot
from src.sandbox.requires import check_src_lock, merge_trees, render_tree


class TestMergeTrees:
    def test_subtrees_union(self):
        tree, notes = merge_trees({"urllib": {"parse": "__safe__"}},
                                  {"urllib": {"request": "__safe__"}})
        assert tree == {"urllib": {"parse": "__safe__", "request": "__safe__"}}
        assert notes == []

    def test_name_lists_union(self):
        tree, notes = merge_trees({"typing": ["Any"]},
                                  {"typing": ["Any", "Self"]})
        assert tree == {"typing": ["Any", "Self"]}
        assert notes and "Self" in notes[0]

    def test_name_source_conflict_raises(self):
        """两份来源写法不同就不并集——不猜用户想要哪一个。"""
        with pytest.raises(ValueError, match="typing"):
            merge_trees({"typing": "__safe__"}, {"typing": "__all__"})

    def test_tree_versus_names_raises(self):
        with pytest.raises(ValueError, match="typing"):
            merge_trees({"typing": ["Any"]}, {"typing": {"get_args": "__safe__"}})

    def test_plugin_only_node_kept(self):
        tree, notes = merge_trees({"math": "__safe__"}, {"socket": "__safe__"})
        assert tree == {"math": "__safe__", "socket": "__safe__"}
        assert notes == []

    def test_user_tree_not_mutated(self):
        base = {"math": "__safe__"}
        merge_trees(base, {"socket": "__safe__"})
        assert base == {"math": "__safe__"}

    def test_illegal_rule_rejected(self):
        with pytest.raises(ValueError):
            merge_trees({}, {"math": 1})

    def test_true_rejected(self):
        """整模块放行这个写法已经不存在了。"""
        with pytest.raises(ValueError):
            merge_trees({}, {"math": True})


class TestSrcLock:
    def test_src_true_rejected(self):
        with pytest.raises(ValueError, match="src"):
            check_src_lock({"src": True})

    def test_unknown_node_rejected(self):
        with pytest.raises(ValueError, match=r"src\.sandbox"):
            check_src_lock({"src": {"sandbox": True}})

    def test_existing_node_allowed(self):
        check_src_lock({"src": {"facade": "__safe__"}})
        check_src_lock({"src": {"core": {"types": "__safe__"}}})

    def test_safe_list_cannot_be_widened(self):
        with pytest.raises(ValueError):
            check_src_lock({"src": {"facade": ["read_json"]}})

    def test_no_src_is_fine(self):
        check_src_lock({"math": "__safe__"})


class TestRenderTree:
    def test_nested_lines(self):
        lines = render_tree({"src": {"facade": "__safe__"}, "math": "__safe__"})
        assert lines == ["src:", "  facade: __safe__", "math: __safe__"]

    def test_name_list(self):
        assert render_tree({"typing": ["Any", "Self"]}) == [
            "typing: [Any, Self]"]


def _plugin(tmp_path: Path, sandbox: object) -> PluginRoot:
    data = {"id": "plug", "version": "2.0.0", "api_version": 2,
            "sandbox": sandbox}
    folder = tmp_path / "plug"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plugin.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return PluginRoot("plug", folder=folder)


class TestManifestRequires:
    def test_requires_parsed(self, tmp_path):
        m = parse_manifest(_plugin(tmp_path, {
            "requires": {"urllib": {"request": "__safe__"},
                         "src": {"facade": "__safe__"}}}))
        assert m.sandbox_requires["urllib"] == {"request": "__safe__"}
        assert m.sandbox_requires["src"] == {"facade": "__safe__"}

    def test_absent_is_empty(self, tmp_path):
        assert parse_manifest(_plugin(tmp_path, None)).sandbox_requires == {}

    def test_allow_removed(self, tmp_path):
        with pytest.raises(ConfigError, match="sandbox.allow 已移除"):
            parse_manifest(_plugin(tmp_path, {"allow": ["socket"]}))

    def test_unknown_key_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match="只支持 requires"):
            parse_manifest(_plugin(tmp_path, {"enabled": True}))

    def test_illegal_rule_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match="非法"):
            parse_manifest(_plugin(tmp_path, {"requires": {"math": 1}}))

    def test_src_lock_enforced(self, tmp_path):
        with pytest.raises(ConfigError, match="src"):
            parse_manifest(_plugin(tmp_path, {"requires": {"src": {"sandbox": ["PathJail"]}}}))

    def test_true_rejected(self, tmp_path):
        """没有整模块放行：``true`` 在清单里直接非法。"""
        with pytest.raises(ConfigError, match="非法"):
            parse_manifest(_plugin(tmp_path, {"requires": {"socket": True}}))
