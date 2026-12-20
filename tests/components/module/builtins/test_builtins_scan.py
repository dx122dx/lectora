# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``builtins.scan`` 单元测试：HTML 解析纯函数部分（不联网）。"""
from __future__ import annotations

from lectora.components.module.builtins.scan import _encode_url, _first_href, _parse_wikitable
from lectora.utils.text import strip_tags

# --------------------------------------------------------------------------- #
# strip_tags（唯一实现：utils.text）
# --------------------------------------------------------------------------- #

class TestStripTags:
    def test_basic(self):
        assert strip_tags("<b>bold</b>") == "bold"

    def test_nbsp(self):
        assert strip_tags("a&nbsp;b") == "a b"

    def test_unescape(self):
        assert strip_tags("&lt;tag&gt;") == "<tag>"

    def test_strip_ws(self):
        assert strip_tags("  x  ") == "x"

    def test_nested(self):
        assert strip_tags("<a><b>c</b></a>") == "c"


# --------------------------------------------------------------------------- #
# _encode_url
# --------------------------------------------------------------------------- #

class TestEncodeUrl:
    def test_ascii(self):
        assert _encode_url("http://x/path") == "http://x/path"

    def test_space(self):
        assert _encode_url("http://x/a b") == "http://x/a%20b"

    def test_chinese(self):
        assert _encode_url("http://x/中") == "http://x/%E4%B8%AD"

    def test_query_preserved(self):
        assert _encode_url("http://x/a?b=c") == "http://x/a?b=c"


# --------------------------------------------------------------------------- #
# _first_href
# --------------------------------------------------------------------------- #

class TestFirstHref:
    def test_basic(self):
        assert _first_href('<a href="/wiki/foo">') == "/wiki/foo"

    def test_with_class(self):
        assert _first_href('<a class="x" href="/wiki/bar">') == "/wiki/bar"

    def test_none(self):
        assert _first_href("no href") == ""


# --------------------------------------------------------------------------- #
# _parse_wikitable
# --------------------------------------------------------------------------- #

class TestParseWikitable:
    def test_no_table(self):
        assert _parse_wikitable("<p>hello</p>", []) == []

    def test_empty_table(self):
        assert _parse_wikitable("<table></table>", []) == []

    def test_simple(self):
        page = (
            '<table class="wikitable">'
            '<tr><th>序号</th><th>作品名称</th></tr>'
            '<tr><td>1</td><td><a href="/wiki/foo">Foo</a></td></tr>'
            '</table>'
        )
        hk = [("序号", "seq"), ("作品名称", "title")]
        out = _parse_wikitable(page, hk)
        assert len(out) == 1
        assert out[0]["seq"] == "1"
        assert out[0]["title"] == "Foo"
        assert out[0]["link"] == "/wiki/foo"

    def test_two_rows(self):
        page = (
            '<table class="wikitable">'
            '<tr><th>名称</th></tr>'
            '<tr><td><a href="/wiki/a">A</a></td></tr>'
            '<tr><td><a href="/wiki/b">B</a></td></tr>'
            '</table>'
        )
        out = _parse_wikitable(page, [("名称", "title")])
        assert len(out) == 2
        assert out[0]["link"] == "/wiki/a"
        assert out[1]["link"] == "/wiki/b"

    def test_fallback_plain_table(self):
        page = (
            '<table>'
            '<tr><th>名称</th></tr>'
            '<tr><td><a href="/wiki/z">Z</a></td></tr>'
            '</table>'
        )
        out = _parse_wikitable(page, [("名称", "title")])
        assert len(out) == 1
        assert out[0]["title"] == "Z"

    def test_empty_rows_skipped(self):
        page = (
            '<table class="wikitable">'
            '<tr><th>名称</th></tr>'
            '<tr></tr>'
            '<tr><td><a href="/wiki/x">X</a></td></tr>'
            '</table>'
        )
        out = _parse_wikitable(page, [("名称", "title")])
        assert len(out) == 1

    def test_unmatched_header_ignored(self):
        page = (
            '<table class="wikitable">'
            '<tr><th>无关键</th></tr>'
            '<tr><td><a href="/wiki/y">Y</a></td></tr>'
            '</table>'
        )
        # header_keys 中没有匹配 "无关键" 的条目 → mapping 为空
        # 但 link 仍会被提取；若 title 也空 → 记录被丢弃
        out = _parse_wikitable(page, [("作品名称", "title")])
        # title 空但 link 存在 → 保留
        assert len(out) == 1
        assert out[0]["link"] == "/wiki/y"
        assert out[0]["title"] == ""

    def test_no_header_row(self):
        # 首行不是 header（没有 <th>），视为数据行
        page = (
            '<table class="wikitable">'
            '<tr><td>1</td><td><a href="/wiki/f">F</a></td></tr>'
            '</table>'
        )
        out = _parse_wikitable(page, [("序号", "seq"), ("名称", "title")])
        # header 是 ["1", "F"]；mapping 空；但 link 提取
        assert len(out) == 1
        assert out[0]["link"] == "/wiki/f"