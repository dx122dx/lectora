# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``pipeline.naming`` 单元测试：文件名清洗 / 分组标题 / 自动命名。"""
from __future__ import annotations

import pytest

from tests.support import make_config, make_library
from lectora.components.content.library import ChainNode, Library
from lectora.components.config import AppConfig
from lectora.core.session import Session
from lectora.components.pipeline.naming import (DEFAULT_CONFIG, _trim_to_volume,
                                 chain_label, safe_name, total_items)
from lectora.components.resource.types import CollectedItem
from lectora.components.pipeline.component import PipelineComponent


def _node(*, name: str = "", title: str = "",
          is_volume: bool = False) -> ChainNode:
    return {"name": name, "title": title, "path": "",
            "is_volume": is_volume, "source": ""}

# --------------------------------------------------------------------------- #
# safe_name
# --------------------------------------------------------------------------- #

class TestSafeName:
    def test_chinese(self):
        assert safe_name("临高启明") == "临高启明"

    def test_ascii(self):
        assert safe_name("hello") == "hello"

    def test_slash(self):
        assert safe_name("a/b") == "a_b"

    def test_backslash(self):
        assert safe_name("a\\b") == "a_b"

    def test_strip_dots(self):
        assert safe_name("...abc...") == "abc"

    def test_strip_spaces(self):
        assert safe_name("  name  ") == "name"

    def test_empty(self):
        assert safe_name("") == "导出"

    def test_only_dots(self):
        assert safe_name("...") == "导出"

    def test_keeps_dash_underscore(self):
        assert safe_name("a-b_c") == "a-b_c"

    def test_keeps_chinese_brackets(self):
        assert safe_name("a（b）") == "a（b）"

    def test_drops_symbols(self):
        assert safe_name("a!@#b") == "ab"


# --------------------------------------------------------------------------- #
# chain_label
# --------------------------------------------------------------------------- #

class TestChainLabel:
    def test_empty(self):
        assert chain_label([]) == ""

    def test_single(self):
        assert chain_label([_node(title="A")]) == "A"

    def test_multiple(self):
        c: list[ChainNode] = [
            _node(title="A"), _node(title="B"), _node(title="C")]
        assert chain_label(c) == "A · B · C"

    def test_custom_sep(self):
        c: list[ChainNode] = [_node(title="A"), _node(title="B")]
        assert chain_label(c, " / ") == "A / B"

    def test_missing_title_uses_name(self):
        c: list[ChainNode] = [_node(name="x"), _node(title="y")]
        assert chain_label(c) == "x · y"

    def test_empty_titles_skipped(self):
        c: list[ChainNode] = [_node(title=""), _node(title="B")]
        assert chain_label(c) == "B"


# --------------------------------------------------------------------------- #
# total_items
# --------------------------------------------------------------------------- #

class TestTotalItems:
    def test_empty(self):
        assert total_items([]) == 0

    def test_one_group(self):
        assert total_items([{"items": [1, 2, 3]}]) == 3

    def test_multiple_groups(self):
        assert total_items([
            {"items": [1, 2]},
            {"items": [3]},
        ]) == 3


# --------------------------------------------------------------------------- #
# _trim_to_volume
# --------------------------------------------------------------------------- #

class TestTrimToVolume:
    def test_empty(self):
        assert _trim_to_volume([]) == []

    def test_only_volumes(self):
        c: list[ChainNode] = [_node(is_volume=True), _node(is_volume=True)]
        assert _trim_to_volume(c) == c

    def test_trailing_chapter(self):
        c: list[ChainNode] = [_node(is_volume=True), _node()]
        assert _trim_to_volume(c) == [_node(is_volume=True)]

    def test_only_chapters(self):
        c: list[ChainNode] = [_node(), _node()]
        assert _trim_to_volume(c) == []

    def test_mixed(self):
        c: list[ChainNode] = [_node(is_volume=True), _node(), _node()]
        assert _trim_to_volume(c) == [_node(is_volume=True)]


# --------------------------------------------------------------------------- #
# auto_name
# --------------------------------------------------------------------------- #

@pytest.fixture
def content_root(tmp_path):
    """content/ 结构：

        content/
          _index.md
          Halu/
            _index.md
            0001/
              _index.md   （第一卷）
              0001.md     （第一章）
              0002.md     （第二章）
    """
    c = tmp_path / "content"
    c.mkdir()
    (c / "_index.md").write_text(
        "---\ntitle: 根\ntype: volume\n---\n", encoding="utf-8")
    halu = c / "Halu"
    halu.mkdir()
    (halu / "_index.md").write_text(
        "---\ntitle: Halu\ntype: volume\n---\n", encoding="utf-8")
    v1 = halu / "0001"
    v1.mkdir()
    (v1 / "_index.md").write_text(
        "---\ntitle: 第一卷\ntype: volume\n---\n", encoding="utf-8")
    (v1 / "0001.md").write_text(
        "---\ntitle: 第一章\n---\n正文一\n", encoding="utf-8")
    (v1 / "0002.md").write_text(
        "---\ntitle: 第二章\n---\n正文二\n", encoding="utf-8")
    return c


@pytest.fixture
def lib(tmp_path, content_root, app_env):
    library = make_library(make_config(root=tmp_path))
    app_env(lib=library)
    return library


class TestAutoName:
    def test_single_dir(self, lib):
        n = Session.current().get[PipelineComponent]().auto_name(
            [{"kind": "dir", "path": "Halu/0001"}], [])
        assert n == "Halu 第一卷"

    def test_single_md(self, lib):
        mds: list[CollectedItem] = [
            {"path": "Halu/0001/0001", "src_target": None}]
        n = Session.current().get[PipelineComponent]().auto_name(
            [{"kind": "md", "path": "Halu/0001/0001"}], mds)
        assert n == "Halu 第一卷_第一章"

    def test_md_range_numeric(self, lib):
        mds: list[CollectedItem] = [
            {"path": "Halu/0001/0001", "src_target": None},
            {"path": "Halu/0001/0002", "src_target": None}]
        n = Session.current().get[PipelineComponent]().auto_name([], mds)
        assert n == "Halu 第一卷_第1-2章"


# --------------------------------------------------------------------------- #
# lectora.utils.paths：文件名 / rel 路径规则（唯一口径）
# --------------------------------------------------------------------------- #

class TestFilenameRules:
    def test_valid_filename_keeps_cjk_punct(self):
        from lectora.utils.paths import is_valid_filename
        assert is_valid_filename("第01章 · 出发（上）.md")

    def test_valid_filename_rejects_dangerous(self):
        from lectora.utils.paths import is_valid_filename
        assert not is_valid_filename("")
        assert not is_valid_filename("..")
        assert not is_valid_filename("a/b")
        assert not is_valid_filename("a\\b")
        assert not is_valid_filename('a"b')
        assert not is_valid_filename("a\x01b")

    def test_valid_rel_path_allows_hierarchy(self):
        from lectora.utils.paths import is_valid_rel_path
        assert is_valid_rel_path("0004/0001")
        assert not is_valid_rel_path("0004\\0001")
        assert not is_valid_rel_path("")

    def test_safe_name_replaces_all_dangerous_chars(self):
        # 危险字符一律换成 _：直接删掉会让 `a:b` 与 `ab` 撞名
        assert safe_name("a:b") == "a_b"
        assert safe_name("a*b?c") == "a_b_c"