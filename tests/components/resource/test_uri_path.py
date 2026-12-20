# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``parse_resource`` 单元测试。"""
from __future__ import annotations

import pytest

from lectora.components.resource.uri import parse_resource

DEFAULT = "constants.json"


# --------------------------------------------------------------------------- #
# 规范 §1.5 中的 6 种形态
# --------------------------------------------------------------------------- #

class TestBasicForms:
    def test_at_dot(self):
        assert parse_resource("@a.b.c") == (DEFAULT, ("a", "b", "c"))

    def test_at_single(self):
        assert parse_resource("@image_bases") == (DEFAULT, ("image_bases",))

    def test_file_dollar_dot(self):
        assert parse_resource("constants.json$a.b") == \
            ("constants.json", ("a", "b"))

    def test_sub_file_dollar_dot(self):
        assert parse_resource("sub/a.json$k") == ("sub/a.json", ("k",))

    def test_sub_file_plain(self):
        assert parse_resource("sub/a.json") == ("sub/a.json", ())

    def test_dir_trailing_slash(self):
        assert parse_resource("sub/") == (f"sub/{DEFAULT}", ())

    def test_empty(self):
        assert parse_resource("") == (DEFAULT, ())
        
    def test_dir_at_field(self):
        assert parse_resource("local/sources/ns/src/@image_bases") == \
            ("local/sources/ns/src/constants.json", ("image_bases",))

    def test_dir_at_field_dotted(self):
        assert parse_resource("sub/@a.b.c") == \
            ("sub/constants.json", ("a", "b", "c"))

    def test_dir_at_field_leading_slash(self):
        assert parse_resource("/local/sources/ns/src/@image_bases") == \
            ("local/sources/ns/src/constants.json", ("image_bases",))

    def test_dir_at_field_custom_default(self):
        assert parse_resource("sub/@x", default_file="meta.json") == \
            ("sub/meta.json", ("x",))


# --------------------------------------------------------------------------- #
# 前导 / 剥离
# --------------------------------------------------------------------------- #

class TestLeadingSlash:
    def test_at(self):
        assert parse_resource("/@a.b") == (DEFAULT, ("a", "b"))

    def test_file(self):
        assert parse_resource("/local/sources/x/constants.json") == \
            ("local/sources/x/constants.json", ())

    def test_dir(self):
        assert parse_resource("/local/sources/x/") == \
            (f"local/sources/x/{DEFAULT}", ())

    def test_multiple(self):
        assert parse_resource("//a/b") == ("a/b", ())


# --------------------------------------------------------------------------- #
# 自定义 default_file
# --------------------------------------------------------------------------- #

class TestCustomDefaultFile:
    def test_empty(self):
        assert parse_resource("", default_file="meta.json") == \
            ("meta.json", ())

    def test_at(self):
        assert parse_resource("@x", default_file="meta.json") == \
            ("meta.json", ("x",))

    def test_dir(self):
        assert parse_resource("d/", default_file="meta.json") == \
            ("d/meta.json", ())


# --------------------------------------------------------------------------- #
# 边界：多点 / 连续点
# --------------------------------------------------------------------------- #

class TestDotEdgeCases:
    def test_leading_dot_after_at(self):
        # "@.a" → dot 段里 ".a" → 过滤空段 → ("a",)
        assert parse_resource("@.a") == (DEFAULT, ("a",))

    def test_trailing_dot_after_at(self):
        assert parse_resource("@a.") == (DEFAULT, ("a",))

    def test_double_dot_after_at(self):
        # "@a..b" → 空段被过滤 → ("a", "b")
        assert parse_resource("@a..b") == (DEFAULT, ("a", "b"))

    def test_dollar_dot_filter(self):
        assert parse_resource("f.json$a..b") == ("f.json", ("a", "b"))


# --------------------------------------------------------------------------- #
# 错误
# --------------------------------------------------------------------------- #

class TestErrors:
    # ---- @ 与 $ 混用 ----

    def test_at_then_dollar_simple(self):
        with pytest.raises(ValueError):
            parse_resource("@a$b")

    def test_at_then_dollar_dotted(self):
        with pytest.raises(ValueError):
            parse_resource("@a.b$c.d")

    # ---- '@' 只能出现在开头 ----

    def test_at_in_middle(self):
        # `@` 不在最后一段开头 → 报错
        with pytest.raises(ValueError):
            parse_resource("foo/bar@baz.json")

    def test_at_after_dollar(self):
        with pytest.raises(ValueError):
            parse_resource("a.json$@b")

    # ---- 空后缀 ----

    def test_empty_at(self):
        with pytest.raises(ValueError):
            parse_resource("@")

    def test_at_only_dots(self):
        with pytest.raises(ValueError):
            parse_resource("@.")

    def test_empty_after_dollar(self):
        with pytest.raises(ValueError):
            parse_resource("constants.json$")

    def test_empty_before_dollar(self):
        with pytest.raises(ValueError):
            parse_resource("$a.b")

    def test_only_dots_after_dollar(self):
        with pytest.raises(ValueError):
            parse_resource("x.json$.")