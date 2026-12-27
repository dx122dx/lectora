# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""本地贡献覆盖层：读取合并 / 类别白名单 / 唯一写入口。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from lectora.components.catalog import SourceInfo
from lectora.components.catalog.kinds import FORMAT_KIND, SOURCE_KIND
from lectora.components.config import ConfigError
from lectora.components.contribution.builtins import register_builtin_kinds
from lectora.components.contribution.registry import Contributions
from lectora.components.module.kinds import MODULE_KIND
from lectora.components.plugin.loader import _merge_overlay
from lectora.components.plugin.overlay import (
    FILENAME, load_overlay, overlay_path, parse_overlay, upsert_overlay)
from lectora.utils.identifier import Identifier

SOURCE_KEY = SOURCE_KIND.id.qualified
FORMAT_KEY = FORMAT_KIND.id.qualified


def _reg() -> Contributions:
    reg = Contributions()
    register_builtin_kinds(reg)
    return reg


def _source_item(name: str = "book-1", **extra) -> dict:
    item = {
        "id": name,
        "description": "测试源",
        "path": f"T/{name}/",
        "pipeline": [{"module": "sudugu:get-book",
                      "params": {"book_id": "1"}}],
    }
    item.update(extra)
    return item


def _format_item(name: str = "my-docx") -> dict:
    return {"id": name, "pipeline": ["lectora:docx-render"]}


def _write(path: Path, raw) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")


class TestPath:
    def test_layout(self, tmp_path):
        p = overlay_path(tmp_path, "sudugu")
        assert p == (tmp_path / "plugins" / "sudugu" / FILENAME)

    def test_same_dir_as_config(self, tmp_path):
        from lectora.components.plugin.settings import settings_path

        assert overlay_path(tmp_path, "ns").parent == settings_path(
            tmp_path, "ns").parent

    @pytest.mark.parametrize("ns", ["", "..", "a/../b", "a/b", "a\\b"])
    def test_bad_namespace_rejected(self, tmp_path, ns):
        with pytest.raises(ValueError):
            overlay_path(tmp_path, ns)

    def test_dotted_namespace_is_fine(self, tmp_path):
        assert overlay_path(tmp_path, "lgqm.halu.lu").name == FILENAME


class TestLoad:
    def test_missing_file_is_empty(self, tmp_path):
        assert load_overlay(tmp_path, "plug", contributions=_reg()) == []

    def test_empty_file_is_empty(self, tmp_path):
        p = overlay_path(tmp_path, "plug")
        p.parent.mkdir(parents=True)
        p.write_text("   \n", encoding="utf-8")
        assert load_overlay(tmp_path, "plug", contributions=_reg()) == []

    def test_reads_source_contribution(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"),
               {SOURCE_KEY: [_source_item("book-1")]})
        (c,) = load_overlay(tmp_path, "plug", contributions=_reg())
        assert c.kind == SOURCE_KIND.id
        assert c.ident == Identifier("plug", "book-1")
        assert c.source == "dynamic:plug"
        assert c.data.description == "测试源"

    def test_reads_format_contribution(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), {FORMAT_KEY: [_format_item()]})
        (c,) = load_overlay(tmp_path, "plug", contributions=_reg())
        assert c.kind == FORMAT_KIND.id
        assert c.ident == Identifier("plug", "my-docx")

    def test_bare_kind_key_is_normalized_to_canonical_on_write(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), {"source": [_source_item()]})
        assert len(load_overlay(tmp_path, "plug", contributions=_reg())) == 1
        upsert_overlay(tmp_path, "plug", "lectora:source",
                       _source_item("book-2"), contributions=_reg())
        raw = json.loads(overlay_path(tmp_path, "plug").read_text("utf-8"))
        assert SOURCE_KEY in raw and "source" not in raw
        assert [x["id"] for x in raw[SOURCE_KEY]] == ["book-1", "book-2"]

    def test_both_kinds_in_one_file(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"),
               {SOURCE_KEY: [_source_item()], FORMAT_KEY: [_format_item()]})
        kinds = {c.kind for c in
                 load_overlay(tmp_path, "plug", contributions=_reg())}
        assert kinds == {SOURCE_KIND.id, FORMAT_KIND.id}

    def test_explicit_ns_name_is_honoured(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"),
               {SOURCE_KEY: [_source_item("lectora:demo")]})
        (c,) = load_overlay(tmp_path, "plug", contributions=_reg())
        assert c.ident == Identifier("lectora", "demo")

    def test_corrupt_json_raises(self, tmp_path):
        p = overlay_path(tmp_path, "plug")
        p.parent.mkdir(parents=True)
        p.write_text("{ 不是 JSON", encoding="utf-8")
        with pytest.raises(ConfigError, match="不是合法 JSON"):
            load_overlay(tmp_path, "plug", contributions=_reg())

    def test_non_object_top_raises(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), [1, 2])
        with pytest.raises(ConfigError, match="顶层必须是对象"):
            load_overlay(tmp_path, "plug", contributions=_reg())

    def test_items_must_be_objects(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), {SOURCE_KEY: ["not-a-dict"]})
        with pytest.raises(ConfigError, match="必须是对象"):
            load_overlay(tmp_path, "plug", contributions=_reg())

    def test_inline_array_required(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), {SOURCE_KEY: "sources.json"})
        with pytest.raises(ConfigError, match="必须是数组"):
            load_overlay(tmp_path, "plug", contributions=_reg())


class TestWhitelist:
    def test_ref_kinds_rejected(self):
        with pytest.raises(ConfigError, match="不允许类别"):
            parse_overlay({"pipeline.module": {"m": "x.y:M"}}, "plug",
                          where="overlay:plug", contributions=_reg())

    def test_bundles_rejected(self):
        with pytest.raises(ConfigError, match="不允许类别"):
            parse_overlay({"pipeline.bundle": {"k": "x.y:B"}}, "plug",
                          where="overlay:plug", contributions=_reg())

    def test_old_plural_key_rejected(self):
        with pytest.raises(ConfigError, match="未知类别"):
            parse_overlay({"sources": []}, "plug", where="overlay:plug",
                          contributions=_reg())

    def test_unknown_kind_rejected(self):
        with pytest.raises(ConfigError, match="未知类别"):
            parse_overlay({"widgets": []}, "plug", where="overlay:plug",
                          contributions=_reg())

    def test_scripts_rejected(self):
        with pytest.raises(ConfigError):
            parse_overlay({"lectora:script": {"s": "x.y:S"}}, "plug",
                          where="overlay:plug", contributions=_reg())

    def test_upsert_rejects_ref_kind(self, tmp_path):
        with pytest.raises(ConfigError, match="不允许写入动态层"):
            upsert_overlay(tmp_path, "plug", MODULE_KIND.id,
                           {"ref": "x.y:M"}, contributions=_reg())

    def test_upsert_rejects_unknown_kind(self, tmp_path):
        with pytest.raises(ConfigError, match="未知贡献类别"):
            upsert_overlay(tmp_path, "plug", "widgets", {},
                           contributions=_reg())

    def test_upsert_rejects_non_dict_item(self, tmp_path):
        with pytest.raises(ConfigError, match="必须是对象"):
            upsert_overlay(tmp_path, "plug", SOURCE_KIND.id, "nope",  # type: ignore[arg-type]
                           contributions=_reg())

    def test_upsert_rejects_cross_namespace(self, tmp_path):
        with pytest.raises(ConfigError, match="只能写本插件命名空间"):
            upsert_overlay(tmp_path, "plug", SOURCE_KIND.id,
                           _source_item("other:book-1"),
                           contributions=_reg())
        assert not overlay_path(tmp_path, "plug").is_file()


class TestUpsert:
    def test_creates_file_and_dirs(self, tmp_path):
        p = upsert_overlay(tmp_path, "plug", SOURCE_KIND.id, _source_item(),
                           contributions=_reg())
        assert p == overlay_path(tmp_path, "plug")
        raw = json.loads(p.read_text(encoding="utf-8"))
        assert [x["id"] for x in raw[SOURCE_KEY]] == ["book-1"]

    def test_same_ident_replaces(self, tmp_path):
        upsert_overlay(tmp_path, "plug", SOURCE_KIND.id, _source_item(),
                       contributions=_reg())
        upsert_overlay(tmp_path, "plug", SOURCE_KIND.id,
                       _source_item(description="改过了"),
                       contributions=_reg())
        (c,) = load_overlay(tmp_path, "plug", contributions=_reg())
        assert c.data.description == "改过了"

    def test_new_ident_appends(self, tmp_path):
        upsert_overlay(tmp_path, "plug", SOURCE_KIND.id, _source_item("a"),
                       contributions=_reg())
        upsert_overlay(tmp_path, "plug", SOURCE_KIND.id, _source_item("b"),
                       contributions=_reg())
        assert [c.ident.name for c in
                load_overlay(tmp_path, "plug", contributions=_reg())] == [
            "a", "b"]

    def test_other_kind_preserved(self, tmp_path):
        upsert_overlay(tmp_path, "plug", SOURCE_KIND.id, _source_item(),
                       contributions=_reg())
        upsert_overlay(tmp_path, "plug", FORMAT_KIND.id, _format_item(),
                       contributions=_reg())
        raw = json.loads(overlay_path(tmp_path, "plug").read_text("utf-8"))
        assert set(raw) == {SOURCE_KEY, FORMAT_KEY}

    def test_broken_existing_item_does_not_block_write(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"),
               {SOURCE_KEY: [{"no_name": True}, _source_item("ok")]})
        upsert_overlay(tmp_path, "plug", SOURCE_KIND.id,
                       _source_item("new"), contributions=_reg())
        raw = json.loads(overlay_path(tmp_path, "plug").read_text("utf-8"))
        assert [x.get("id") for x in raw[SOURCE_KEY]] == [None, "ok", "new"]

    def test_non_list_existing_value_raises(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), {SOURCE_KEY: {"a": 1}})
        with pytest.raises(ConfigError, match="不是数组"):
            upsert_overlay(tmp_path, "plug", SOURCE_KIND.id, _source_item(),
                           contributions=_reg())

    def test_round_trip_and_atomic_valid_json(self, tmp_path):
        upsert_overlay(tmp_path, "plug", SOURCE_KIND.id, _source_item(),
                       contributions=_reg())
        raw = json.loads(overlay_path(tmp_path, "plug").read_text("utf-8"))
        assert isinstance(raw, dict)
        assert len(load_overlay(tmp_path, "plug",
                                contributions=_reg())) == 1


class TestMergeIntoRegistry:
    def test_merges_into_registry(self, tmp_path):
        upsert_overlay(tmp_path, "plug", SOURCE_KIND.id,
                       _source_item("book-9"), contributions=_reg())
        reg = _reg()
        assert _merge_overlay("plug", tmp_path, reg) == 1
        assert reg.resolve(SOURCE_KIND.id, "plug:book-9").ident.name \
            == "book-9"

    def test_overlay_overrides_plugin_declaration(self, tmp_path):
        reg = _reg()
        with reg.transaction("plug"):
            reg.contribute(
                SOURCE_KIND.id, Identifier("plug", "book-1"),
                SourceInfo(id="book-1", namespace="plug",
                           description="插件自带"),
                source="plugin:plug")
        upsert_overlay(tmp_path, "plug", SOURCE_KIND.id,
                       _source_item("book-1", description="本地覆盖"),
                       contributions=reg)
        _merge_overlay("plug", tmp_path, reg)
        got = reg.resolve(SOURCE_KIND.id, "plug:book-1")
        assert got.source == "dynamic:plug"
        assert got.data.description == "本地覆盖"

    def test_missing_overlay_is_noop(self, tmp_path):
        reg = _reg()
        assert _merge_overlay("plug", tmp_path, reg) == 0
        assert reg.kinds() == (MODULE_KIND.id,)

    def test_broken_overlay_fails_loud(self, tmp_path):
        p = overlay_path(tmp_path, "plug")
        p.parent.mkdir(parents=True)
        p.write_text("{ 坏了", encoding="utf-8")
        with pytest.raises(ConfigError):
            _merge_overlay("plug", tmp_path, _reg())
