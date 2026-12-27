# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""plugin.json v2：元数据校验、原始 provides 保留与封闭 hooks。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from lectora.components.catalog.kinds import SOURCE_KIND
from lectora.components.config import ConfigError
from lectora.components.contribution.builtins import register_builtin_kinds
from lectora.components.contribution.registry import Contributions
from lectora.components.module.kinds import MODULE_KIND
from lectora.components.plugin.declarations import summarize
from lectora.components.plugin.manifest import parse_manifest
from lectora.components.plugin.root import PluginRoot


def _plugin(tmp_path: Path, manifest: dict,
            name: str = "plug") -> PluginRoot:
    folder = tmp_path / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plugin.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return PluginRoot(name, folder=folder)


def _manifest(tmp_path: Path, **extra):
    base = {"id": "plug", "version": "2.0.0", "api_version": 2}
    base.update(extra)
    return parse_manifest(_plugin(tmp_path, base))


def _reg() -> Contributions:
    reg = Contributions()
    register_builtin_kinds(reg)
    return reg


class TestProvides:
    def test_minimal_manifest_has_raw_empty_provides(self, tmp_path):
        m = _manifest(tmp_path)
        assert m.provides == {}
        assert m.hooks == {}
        assert m.user_params == []
        assert m.api_version == 2

    def test_provides_kept_raw(self, tmp_path):
        raw = {
            "lectora:pipeline.module": {
                "get-book": {"ref": "modules.book:GET_BOOK",
                             "description": "抓书籍页"}},
            "source": ["sources.json"],
        }
        m = _manifest(tmp_path, provides=raw)
        assert m.provides == raw

    def test_user_params_stay_top_level(self, tmp_path):
        m = _manifest(tmp_path, user_params=["base_url"])
        assert m.user_params == ["base_url"]

    @pytest.mark.parametrize("hooks", [
        {"init": "webview.pages:initialize"},
        {"init": "pkg.mod:init"},
    ])
    def test_hooks_init_accepted(self, tmp_path, hooks):
        m = _manifest(tmp_path, hooks=hooks)
        assert m.hooks == hooks

    @pytest.mark.parametrize("hooks,msg", [
        (["init"], "必须是对象"),
        ({"unknown": "pkg.mod:init"}, "未知挂钩"),
        ({"init": 123}, "引用字符串"),
        ({"init": "pkg.mod"}, "pkg.mod:ATTR"),
        ({"init": ":init"}, "pkg.mod:ATTR"),
        ({"init": "pkg.mod:"}, "pkg.mod:ATTR"),
    ])
    def test_bad_hooks_rejected(self, tmp_path, hooks, msg):
        with pytest.raises(ConfigError, match=msg):
            _manifest(tmp_path, hooks=hooks)


class TestSummarize:
    def test_groups_in_declaration_order(self):
        reg = _reg()
        assert summarize({
            "lectora:pipeline.module": {"m1": "x.y:M"},
            "lectora:source": ["s.json"],
        }, contributions=reg) == [("模块", ["m1"]), ("数据源", ["s.json"])]

    def test_same_kind_appears_once(self):
        reg = _reg()
        assert summarize({"lectora:source": ["a.json", "b.json"]},
                         contributions=reg) == [("数据源", ["a.json", "b.json"])]

    def test_empty_and_unknown_labels(self):
        assert summarize({}) == []
        assert summarize({"widgets": []}, contributions=_reg()) == [
            ("widgets", [])]

    def test_raw_labels_without_registry(self):
        assert summarize({"lectora:pipeline.module": {"m": "x.y:M"}}) == [
            ("lectora:pipeline.module", ["m"])]


class TestIdentity:
    def test_id_and_name(self, tmp_path: Path):
        m = _manifest(tmp_path, id="plug", name="示例插件")
        assert (m.id, m.name) == ("plug", "示例插件")
        assert m.display_name == "示例插件"

    def test_name_optional_falls_back_to_id(self, tmp_path: Path):
        m = _manifest(tmp_path)
        assert m.name == ""
        assert m.display_name == "plug"

    def test_explicit_null_name_falls_back(self, tmp_path: Path):
        m = _manifest(tmp_path, name=None)
        assert m.name == ""
        assert m.display_name == "plug"

    def test_folder_name_may_differ_from_id(self, tmp_path: Path):
        root = _plugin(
            tmp_path, {"id": "plug", "version": "2.0.0", "api_version": 2},
            name="folder-x")
        m = parse_manifest(root)
        assert (m.id, root.name) == ("plug", "folder-x")

    def test_missing_id_rejected(self, tmp_path: Path):
        with pytest.raises(ConfigError, match="缺少 id"):
            parse_manifest(_plugin(tmp_path, {
                "version": "2.0.0", "api_version": 2}))

    def test_name_cannot_substitute_id(self, tmp_path: Path):
        with pytest.raises(ConfigError, match="不能代替 id"):
            parse_manifest(_plugin(tmp_path, {
                "name": "示例插件", "version": "2.0.0", "api_version": 2}))

    @pytest.mark.parametrize("bad", ["a/b", "a:b", "a!b", ".."])
    def test_illegal_id_rejected(self, tmp_path: Path, bad):
        with pytest.raises(ConfigError, match="id 非法|缺少 id"):
            parse_manifest(_plugin(tmp_path, {
                "id": bad, "version": "2.0.0", "api_version": 2}))


class TestRejections:
    @pytest.mark.parametrize("key", ["modules", "bundles", "sources",
                                     "export_configs"])
    def test_legacy_top_level_field(self, tmp_path, key):
        with pytest.raises(ConfigError) as ei:
            _manifest(tmp_path, **{key: [] if key != "bundles" else {}})
        msg = str(ei.value)
        assert repr(key) in msg and "provides" in msg

    def test_api_version_1_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match="不受支持"):
            parse_manifest(_plugin(tmp_path, {
                "id": "plug", "version": "1.0.0", "api_version": 1}))

    def test_provides_must_be_object(self, tmp_path):
        with pytest.raises(ConfigError, match="必须是对象"):
            _manifest(tmp_path, provides=["sources.json"])

    def test_provides_values_are_not_validated_at_discovery(self, tmp_path):
        """Kind 规则与插件代码都延迟到加载阶段。"""
        m = _manifest(tmp_path, provides={
            "widgets": [],
            "lectora:pipeline.module": {"m": 123},
            "lectora:source": ["../outside.json"],
        })
        assert set(m.provides) == {
            "widgets", "lectora:pipeline.module", "lectora:source"}


class TestNoPluginCodeImport:
    def test_parse_does_not_import(self, tmp_path):
        _manifest(tmp_path, provides={
            "lectora:pipeline.module": {
                "ghost": "no_such_package_xyz.sub:ATTR"}})
        assert "no_such_package_xyz" not in sys.modules
