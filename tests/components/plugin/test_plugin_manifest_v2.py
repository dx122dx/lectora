# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""plugin.json v2：类别表驱动的声明解析 + 旧字段明确报错。

口径（``api_version`` 2 起）：

- 贡献项**只**从 ``provides`` 读；顶层只留元数据与 ``user_params``；
- 简写 ``"pkg.mod:ATTR"`` 与展开式 ``{"ref": ..., "description": ...}`` 等价；
- 旧顶层字段（``modules`` / ``bundles`` / ``sources`` / ``export_configs``）
  **报错**并给出迁移写法 —— 键校验是「已知键宽容」，不显式拦会静默失效；
- 未知类别 / 单数类别名 / 非法引用 / 路径越界都要早失败；
- 解析**不 import 插件代码**（``PluginView`` 的只读发现性质）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from lectora.components.config import ConfigError
from lectora.components.plugin.contribution import KIND_MODULE, KIND_SOURCE
from lectora.components.plugin.kinds import (KIND_SPECS, KIND_SPECS_BY_KEY, parse_provides,
                              summarize)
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


# --------------------------------------------------------------------------- #
# 正常路径
# --------------------------------------------------------------------------- #

class TestProvides:
    def test_minimal_manifest_has_no_declarations(self, tmp_path):
        """最小插件（只有元数据）是合法的：声明为空。"""
        m = _manifest(tmp_path)
        assert m.declarations == []
        assert m.declarations_of(KIND_MODULE) == []
        assert m.user_params == []
        assert m.api_version == 2

    def test_shorthand_ref(self, tmp_path):
        m = _manifest(tmp_path, provides={
            "modules": {"get-book": "modules.book:GET_BOOK"}})
        decl = m.declarations_of(KIND_MODULE)[0]
        assert (decl.kind, decl.id, decl.ref) == (
            KIND_MODULE, "get-book", "modules.book:GET_BOOK")
        assert decl.label == "get-book"
        assert decl.description == ""

    def test_expanded_ref_with_description(self, tmp_path):
        m = _manifest(tmp_path, provides={"modules": {
            "get-book": {"ref": "modules.book:GET_BOOK",
                         "description": "抓书籍页"}}})
        decl = m.declarations_of(KIND_MODULE)[0]
        assert decl.ref == "modules.book:GET_BOOK"
        assert decl.description == "抓书籍页"
        assert decl.extra == {"description": "抓书籍页"}

    def test_file_kind(self, tmp_path):
        m = _manifest(tmp_path, provides={"sources": ["sources.json"]})
        decl = m.declarations_of(KIND_SOURCE)[0]
        assert (decl.kind, decl.rel, decl.id) == (
            KIND_SOURCE, "sources.json", "")
        assert decl.label == "sources.json"

    def test_declaration_order_is_json_order(self, tmp_path):
        m = _manifest(tmp_path, provides={
            "sources": ["b.json", "a.json"],
            "modules": {"m2": "x.y:M", "m1": "x.y:M"}})
        assert [d.label for d in m.declarations_of(KIND_SOURCE)] == [
            "b.json", "a.json"]
        assert [d.label for d in m.declarations_of(KIND_MODULE)] == ["m2", "m1"]

    def test_empty_kind_values_are_ok(self, tmp_path):
        m = _manifest(tmp_path, provides={"modules": {}, "sources": []})
        assert m.declarations == []

    def test_user_params_stay_top_level(self, tmp_path):
        m = _manifest(tmp_path, user_params=["base_url"])
        assert m.user_params == ["base_url"]

    def test_table_has_both_indexes(self):
        """类别表两个索引都齐：声明侧按复数键、登记侧按单数 kind。"""
        assert set(KIND_SPECS_BY_KEY) == {"modules", "bundles", "sources",
                                          "formats", "scripts", "commands",
                                          "origins", "runners", "pages",
                                          "panels"}
        assert set(KIND_SPECS) == {s.kind for s in KIND_SPECS.values()}
        for key, spec in KIND_SPECS_BY_KEY.items():
            assert KIND_SPECS[spec.kind] is spec
            assert spec.key == key


class TestSummarize:
    def test_groups_in_declaration_order(self):
        decls = parse_provides({
            "modules": {"m1": "x.y:M"},
            "sources": ["s.json"],
        }, where="provides")
        assert summarize(decls) == [("模块", ["m1"]), ("数据源", ["s.json"])]

    def test_same_kind_appears_once(self):
        decls = parse_provides({"sources": ["a.json", "b.json"]},
                              where="provides")
        assert summarize(decls) == [("数据源", ["a.json", "b.json"])]

    def test_empty(self):
        assert summarize([]) == []


# --------------------------------------------------------------------------- #
# 错误路径
# --------------------------------------------------------------------------- #

class TestIdentity:
    """**插件 id 与 name 分开**：id 是命名空间 / 唯一身份，name 只是展示名。"""

    def test_id_and_name(self, tmp_path: Path):
        m = _manifest(tmp_path, id="plug", name="示例插件")
        assert (m.id, m.name) == ("plug", "示例插件")
        assert m.display_name == "示例插件"

    def test_name_optional_falls_back_to_id(self, tmp_path: Path):
        """``name`` 可省：展示层回落 id（数据层不拿 id 冒充 name）。"""
        m = _manifest(tmp_path)
        assert m.name == ""
        assert m.display_name == "plug"

    def test_explicit_null_name_falls_back(self, tmp_path: Path):
        m = _manifest(tmp_path, name=None)
        assert m.name == ""
        assert m.display_name == "plug"

    def test_folder_name_may_differ_from_id(self, tmp_path: Path):
        """**目录名只是文件夹名**：与 id 不一致也正常加载（不再互相当身份）。"""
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
        """``name`` 只是展示名，不能代替 id（否则身份会随展示名漂移）。"""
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
        """旧字段给出**迁移写法**，而不是静默忽略。"""
        with pytest.raises(ConfigError) as ei:
            _manifest(tmp_path, **{key: [] if key != "bundles" else {}})
        msg = str(ei.value)
        assert repr(key) in msg and "provides" in msg

    def test_api_version_1_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match="不受支持"):
            parse_manifest(_plugin(tmp_path, {
                "id": "plug", "version": "1.0.0", "api_version": 1}))

    def test_unknown_category(self, tmp_path):
        with pytest.raises(ConfigError, match="未知类别"):
            _manifest(tmp_path, provides={"widgets": []})

    @pytest.mark.parametrize("key", ["module", "source", "format", "bundle",
                                     "script"])
    def test_singular_category_key_rejected(self, tmp_path, key):
        """``provides`` 的键是**复数**声明名；单数（内部类别名）一律拒绝。"""
        with pytest.raises(ConfigError, match="未知类别"):
            _manifest(tmp_path, provides={key: []})

    def test_provides_must_be_object(self, tmp_path):
        with pytest.raises(ConfigError, match="必须是对象"):
            _manifest(tmp_path, provides=["sources.json"])

    def test_ref_kind_must_be_object(self, tmp_path):
        with pytest.raises(ConfigError, match="必须是对象"):
            _manifest(tmp_path, provides={"modules": ["modules.book:GET"]})

    def test_file_kind_must_be_list(self, tmp_path):
        with pytest.raises(ConfigError, match="必须是数组"):
            _manifest(tmp_path, provides={"sources": "sources.json"})

    def test_ref_without_colon(self, tmp_path):
        with pytest.raises(ConfigError, match="pkg.mod:ATTR"):
            _manifest(tmp_path, provides={"modules": {"m": "modules.book"}})

    def test_ref_bad_shape(self, tmp_path):
        with pytest.raises(ConfigError, match="引用字符串或对象"):
            _manifest(tmp_path, provides={"modules": {"m": 123}})

    def test_source_path_escape_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match=r"\.\."):
            _manifest(tmp_path, provides={"sources": ["../outside.json"]})

    def test_source_absolute_path_rejected(self, tmp_path):
        with pytest.raises(ConfigError, match="绝对路径"):
            _manifest(tmp_path, provides={"sources": ["/etc/passwd"]})


class TestNoPluginCodeImport:
    def test_parse_does_not_import(self, tmp_path):
        """声明里写什么都不在解析期被 import —— 只读发现的前提。"""
        m = _manifest(tmp_path, provides={
            "modules": {"ghost": "no_such_package_xyz.sub:ATTR"}})
        assert [d.id for d in m.declarations_of(KIND_MODULE)] == ["ghost"]
        assert "no_such_package_xyz" not in sys.modules
