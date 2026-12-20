# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""本地贡献覆盖层：读取合并 / 类别白名单 / 唯一写入口。

- **读合并**：覆盖层贡献进登记表，且同名**覆盖**插件自带的声明；
- **白名单**：只放行数据型类别 —— 引用型（modules/bundles）与脚本一律报错，
  否则「往 assets 放个 JSON」就等于往进程注入可执行引用；
- **写入口**：``upsert_overlay`` 的同标识替换 / 新标识追加 / 命名空间约束 /
  落点固定在 ``assets/local/plugins/<ns>/``。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from lectora.components.config import ConfigError
from lectora.components.catalog import SourceInfo
from lectora.utils.identifier import Identifier
from lectora.components.plugin.contribution import KIND_FORMAT, KIND_MODULE, KIND_SOURCE
from lectora.components.plugin.loader import _merge_overlay
from lectora.components.plugin.overlay import (FILENAME, load_overlay, overlay_path,
                                parse_overlay, upsert_overlay)
from lectora.components.plugin.registry import PluginRegistry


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
    return {"id": name, "pipeline": ["builtin:docx-render"]}


def _write(path: Path, raw) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")


# --------------------------------------------------------------------------- #
# 落点
# --------------------------------------------------------------------------- #

class TestPath:
    def test_layout(self, tmp_path):
        """与插件配置同目录（``data/plugins/<ns>/``）—— 一个插件的数据只在一处。"""
        p = overlay_path(tmp_path, "sudugu")
        assert p == (tmp_path / "plugins" / "sudugu" / FILENAME)

    def test_same_dir_as_config(self, tmp_path):
        from lectora.components.plugin.settings import settings_path

        assert overlay_path(tmp_path, "ns").parent == settings_path(
            tmp_path, "ns").parent

    @pytest.mark.parametrize("ns", ["", "..", "a/../b", "a/b", "a\\b"])
    def test_bad_namespace_rejected(self, tmp_path, ns):
        """这是个**可写**路径：ns 形态不合法直接拒（校验实现与配置同源）。"""
        with pytest.raises(ValueError):
            overlay_path(tmp_path, ns)

    def test_dotted_namespace_is_fine(self, tmp_path):
        """插件名带点是常态（``lgqm.halu.lu``），不能误伤。"""
        assert overlay_path(tmp_path, "lgqm.halu.lu").name == FILENAME


# --------------------------------------------------------------------------- #
# 读
# --------------------------------------------------------------------------- #

class TestLoad:
    def test_missing_file_is_empty(self, tmp_path):
        assert load_overlay(tmp_path, "plug") == []

    def test_empty_file_is_empty(self, tmp_path):
        p = overlay_path(tmp_path, "plug")
        p.parent.mkdir(parents=True)
        p.write_text("   \n", encoding="utf-8")
        assert load_overlay(tmp_path, "plug") == []

    def test_reads_source_contribution(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"),
               {"sources": [_source_item("book-1")]})
        (c,) = load_overlay(tmp_path, "plug")
        assert c.kind == KIND_SOURCE
        assert c.ident == Identifier("plug", "book-1")
        assert c.source == "dynamic:plug"
        assert c.data.description == "测试源"

    def test_reads_format_contribution(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), {"formats": [_format_item()]})
        (c,) = load_overlay(tmp_path, "plug")
        assert c.kind == KIND_FORMAT
        assert c.ident == Identifier("plug", "my-docx")

    def test_both_kinds_in_one_file(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"),
               {"sources": [_source_item()], "formats": [_format_item()]})
        kinds = {c.kind for c in load_overlay(tmp_path, "plug")}
        assert kinds == {KIND_SOURCE, KIND_FORMAT}

    def test_explicit_ns_name_is_honoured(self, tmp_path):
        """条目自带 ``ns:bare`` 时以它为准（不强制套上插件命名空间）。"""
        _write(overlay_path(tmp_path, "plug"),
               {"sources": [_source_item("builtin:demo")]})
        (c,) = load_overlay(tmp_path, "plug")
        assert c.ident == Identifier("builtin", "demo")

    def test_corrupt_json_raises(self, tmp_path):
        p = overlay_path(tmp_path, "plug")
        p.parent.mkdir(parents=True)
        p.write_text("{ 不是 JSON", encoding="utf-8")
        with pytest.raises(ConfigError, match="不是合法 JSON"):
            load_overlay(tmp_path, "plug")

    def test_non_object_top_raises(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), [1, 2])
        with pytest.raises(ConfigError, match="顶层必须是对象"):
            load_overlay(tmp_path, "plug")

    def test_items_must_be_objects(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), {"sources": ["not-a-dict"]})
        with pytest.raises(ConfigError, match="必须是对象"):
            load_overlay(tmp_path, "plug")

    def test_inline_array_required(self, tmp_path):
        """覆盖层是**内联条目**数组，不指向文件（与 provides 不同）。"""
        _write(overlay_path(tmp_path, "plug"), {"sources": "sources.json"})
        with pytest.raises(ConfigError, match="必须是数组"):
            load_overlay(tmp_path, "plug")


# --------------------------------------------------------------------------- #
# 白名单（安全红线）
# --------------------------------------------------------------------------- #

class TestWhitelist:
    def test_ref_kinds_rejected(self):
        with pytest.raises(ConfigError, match="不允许类别"):
            parse_overlay({"modules": {"m": "x.y:M"}}, "plug",
                          where="overlay:plug")

    def test_bundles_rejected(self):
        with pytest.raises(ConfigError, match="不允许类别"):
            parse_overlay({"bundles": {"k": "x.y:B"}}, "plug",
                          where="overlay:plug")

    def test_unknown_kind_rejected(self):
        with pytest.raises(ConfigError, match="未知类别"):
            parse_overlay({"widgets": []}, "plug", where="overlay:plug")

    def test_scripts_rejected(self):
        """脚本类别（引用型）绝不能经数据文件注入。"""
        with pytest.raises(ConfigError):
            parse_overlay({"scripts": {"s": "x.y:S"}}, "plug",
                          where="overlay:plug")

    def test_upsert_rejects_ref_kind(self, tmp_path):
        with pytest.raises(ConfigError, match="不允许写入动态层"):
            upsert_overlay(tmp_path, "plug", KIND_MODULE, {"ref": "x.y:M"})

    def test_upsert_rejects_unknown_kind(self, tmp_path):
        with pytest.raises(ConfigError, match="未知贡献类别"):
            upsert_overlay(tmp_path, "plug", "widgets", {})

    def test_upsert_rejects_non_dict_item(self, tmp_path):
        with pytest.raises(ConfigError, match="必须是对象"):
            # 故意传错类型：验的是运行时的类型拦截，不是静态类型
            upsert_overlay(tmp_path, "plug", KIND_SOURCE, "nope")  # type: ignore[arg-type]

    def test_upsert_rejects_cross_namespace(self, tmp_path):
        """``name: "other:x"`` 这类跨命名空间注入必须挡住。"""
        with pytest.raises(ConfigError, match="只能写本插件命名空间"):
            upsert_overlay(tmp_path, "plug", KIND_SOURCE,
                           _source_item("other:book-1"))
        assert not overlay_path(tmp_path, "plug").is_file()


# --------------------------------------------------------------------------- #
# 写
# --------------------------------------------------------------------------- #

class TestUpsert:
    def test_creates_file_and_dirs(self, tmp_path):
        p = upsert_overlay(tmp_path, "plug", KIND_SOURCE, _source_item())
        assert p == overlay_path(tmp_path, "plug")
        raw = json.loads(p.read_text(encoding="utf-8"))
        assert [x["id"] for x in raw["sources"]] == ["book-1"]

    def test_same_ident_replaces(self, tmp_path):
        upsert_overlay(tmp_path, "plug", KIND_SOURCE, _source_item())
        upsert_overlay(tmp_path, "plug", KIND_SOURCE,
                       _source_item(description="改过了"))
        (c,) = load_overlay(tmp_path, "plug")
        assert c.data.description == "改过了"

    def test_new_ident_appends(self, tmp_path):
        upsert_overlay(tmp_path, "plug", KIND_SOURCE, _source_item("a"))
        upsert_overlay(tmp_path, "plug", KIND_SOURCE, _source_item("b"))
        assert [c.ident.name for c in load_overlay(tmp_path, "plug")] == [
            "a", "b"]

    def test_other_kind_preserved(self, tmp_path):
        upsert_overlay(tmp_path, "plug", KIND_SOURCE, _source_item())
        upsert_overlay(tmp_path, "plug", KIND_FORMAT, _format_item())
        raw = json.loads(overlay_path(tmp_path, "plug").read_text("utf-8"))
        assert set(raw) == {"sources", "formats"}

    def test_broken_existing_item_does_not_block_write(self, tmp_path):
        """坏条目留给读路径报错，但不该挡住新条目的写入。"""
        _write(overlay_path(tmp_path, "plug"),
               {"sources": [{"no_name": True}, _source_item("ok")]})
        upsert_overlay(tmp_path, "plug", KIND_SOURCE, _source_item("new"))
        raw = json.loads(overlay_path(tmp_path, "plug").read_text("utf-8"))
        assert [x.get("id") for x in raw["sources"]] == [None, "ok", "new"]

    def test_non_list_existing_value_raises(self, tmp_path):
        _write(overlay_path(tmp_path, "plug"), {"sources": {"a": 1}})
        with pytest.raises(ConfigError, match="不是数组"):
            upsert_overlay(tmp_path, "plug", KIND_SOURCE, _source_item())

    def test_round_trip_and_atomic_valid_json(self, tmp_path):
        """写盘后文件必须是完整合法 JSON（原子写）。"""
        upsert_overlay(tmp_path, "plug", KIND_SOURCE, _source_item())
        raw = json.loads(overlay_path(tmp_path, "plug").read_text("utf-8"))
        assert isinstance(raw, dict)
        assert len(load_overlay(tmp_path, "plug")) == 1


# --------------------------------------------------------------------------- #
# 与加载器合并
# --------------------------------------------------------------------------- #

class TestMergeIntoRegistry:
    def test_merges_into_registry(self, tmp_path):
        upsert_overlay(tmp_path, "plug", KIND_SOURCE, _source_item("book-9"))
        reg = PluginRegistry()
        assert _merge_overlay("plug", tmp_path, reg) == 1
        assert reg.contributions.resolve(KIND_SOURCE, "plug:book-9").ident.name \
            == "book-9"

    def test_overlay_overrides_plugin_declaration(self, tmp_path):
        """同名：插件自带先登记、覆盖层后登记 → 后者生效（用户本地优先）。"""
        reg = PluginRegistry()
        reg.contributions.contribute(
            KIND_SOURCE, Identifier("plug", "book-1"),
            SourceInfo(id="book-1", namespace="plug", description="插件自带"),
            source="plugin:plug")
        upsert_overlay(tmp_path, "plug", KIND_SOURCE,
                       _source_item("book-1", description="本地覆盖"))
        _merge_overlay("plug", tmp_path, reg)
        got = reg.contributions.resolve(KIND_SOURCE, "plug:book-1")
        assert got.source == "dynamic:plug"
        assert got.data.description == "本地覆盖"

    def test_missing_overlay_is_noop(self, tmp_path):
        reg = PluginRegistry()
        assert _merge_overlay("plug", tmp_path, reg) == 0
        assert reg.contributions.kinds() == ()

    def test_broken_overlay_fails_loud(self, tmp_path):
        """fail-loud：静默忽略会表现为「我加的书莫名不见了」。"""
        p = overlay_path(tmp_path, "plug")
        p.parent.mkdir(parents=True)
        p.write_text("{ 坏了", encoding="utf-8")
        with pytest.raises(ConfigError):
            _merge_overlay("plug", tmp_path, PluginRegistry())
