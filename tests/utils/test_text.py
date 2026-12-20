# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``utils.text``：相对链接解析、短摘要、XML 控制字符清洗
（``strip_tags`` 见 test_builtins_scan）。"""
from __future__ import annotations

import pytest

from lectora.components.content.frontmatter import strip_front_matter
from lectora.utils.text import (
    resolve_url, short_digest, validate_encoding, xml_safe,
)


class TestXmlSafe:
    """XML 非法控制字符的唯一剔除点（``\\t`` / ``\\n`` / ``\\r`` 保留）。"""

    def test_all_illegal_ranges_removed(self):
        assert xml_safe("a\x00b\x02c\x08d\x0be\x0cf\x1fg\x7f") == "abcdefg"

    def test_whitespace_kept(self):
        assert xml_safe("a\tb\nc\rd") == "a\tb\nc\rd"

    def test_plain_text_untouched(self):
        assert xml_safe("临高启明\n正文") == "临高启明\n正文"
        assert xml_safe("") == ""

    def test_non_str_coerced(self):
        assert xml_safe(None) == "None"
        assert xml_safe(12) == "12"


class TestValidateEncoding:
    """编解码名是**开放**取值：只问"存不存在"，不做白名单。"""

    def test_common_codecs(self):
        assert validate_encoding("utf-8") == "utf-8"
        assert validate_encoding(" gb18030 ") == "gb18030"   # 顺手去空白
        assert validate_encoding("gbk") == "gbk"
        assert validate_encoding("utf-16") == "utf-16"

    def test_alias_accepted(self):
        assert validate_encoding("UTF8") == "UTF8"

    def test_unknown_codec(self):
        with pytest.raises(ValueError, match="未知编码"):
            validate_encoding("nope-8")

    def test_empty(self):
        with pytest.raises(ValueError, match="不能为空"):
            validate_encoding("")
        with pytest.raises(ValueError, match="不能为空"):
            validate_encoding(None)


class TestResolveUrl:
    def test_absolute_untouched(self):
        assert resolve_url("https://x/y", "https://b") == "https://x/y"
        assert resolve_url("//cdn/x", "https://b") == "//cdn/x"

    def test_root_relative(self):
        assert resolve_url("/a/b", "https://b/") == "https://b/a/b"

    def test_relative(self):
        assert resolve_url("c.html", "https://b/d/") == "https://b/d/c.html"

    def test_empty_link_returns_empty(self):
        assert resolve_url("", "https://b") == ""

    def test_missing_base(self):
        assert resolve_url("/a", "") == "/a"


class TestFrontMatter:
    def test_block_shape(self):
        from lectora.components.content.frontmatter import front_matter
        out = front_matter({"title": "第一章", "author": "某某"})
        assert out == "---\ntitle: 第一章\nauthor: 某某\n---\n"

    def test_roundtrip_via_parse(self):
        from lectora.components.content.frontmatter import parse_front_matter
        from lectora.components.content.frontmatter import front_matter
        text = front_matter({"title": "临高启明外传",
                             "tags": ["同人", "穿越"]}) + "\n正文\n"
        meta = parse_front_matter(text)
        assert meta["title"] == "临高启明外传"
        assert meta["tags"] == ["同人", "穿越"]
        assert strip_front_matter(text).strip() == "正文"

    def test_newline_in_value_is_preserved(self):
        """手写版会把换行折叠成空格（静默变形）；safe_dump 保真。"""
        from lectora.components.content.frontmatter import parse_front_matter
        from lectora.components.content.frontmatter import front_matter
        meta = parse_front_matter(
            front_matter({"title": "含\n换行的标题"}) + "\n正文\n")
        assert meta["title"] == "含\n换行的标题"

    def test_nested_pipeline_params(self):
        from lectora.components.content.frontmatter import parse_front_matter
        from lectora.components.content.frontmatter import front_matter
        meta = parse_front_matter(
            front_matter({"pipeline_params": {0: {"url": "https://x/y"}}})
            + "\n正文\n")
        assert meta["pipeline_params"][0]["url"] == "https://x/y"

    def test_risky_scalars(self):
        from lectora.components.content.frontmatter import parse_front_matter
        from lectora.components.content.frontmatter import front_matter
        meta = parse_front_matter(
            front_matter({"a": "[方括号] 开头", "b": ": 冒号开头",
                          "c": "结尾空格 "}) + "\n正文\n")
        assert meta["a"] == "[方括号] 开头"
        assert meta["b"] == ": 冒号开头"
        assert meta["c"] == "结尾空格 "


class TestShortDigest:
    def test_default_length(self):
        assert len(short_digest("x")) == 16

    def test_custom_length(self):
        assert len(short_digest("x", 12)) == 12

    def test_stable_and_distinct(self):
        assert short_digest("x") == short_digest("x")
        assert short_digest("x") != short_digest("y")

    def test_is_hex(self):
        assert all(c in "0123456789abcdef" for c in short_digest("x"))
