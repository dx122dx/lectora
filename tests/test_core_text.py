# -*- coding: utf-8 -*-
"""``core.text``：相对链接解析与短摘要（``strip_tags`` 见 test_builtins_scan）。"""
from __future__ import annotations

from src.core.text import resolve_url, short_digest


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
        assert resolve_url(None, "https://b") == ""

    def test_missing_base(self):
        assert resolve_url("/a", "") == "/a"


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
