# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Identifier 解析与 resolve 语义。"""
from __future__ import annotations

import pytest

from lectora.utils.identifier import (BUILTIN_NAMESPACE, Identifier,
                                 IdentifierError, resolve, same_identifier)

# --------------------------------------------------------------------------- #
# parse
# --------------------------------------------------------------------------- #

def test_parse_bare_name():
    i = Identifier.parse("foo")
    assert i.namespace == ""
    assert i.name == "foo"
    assert i.is_bare
    assert not i.is_builtin


def test_parse_qualified():
    i = Identifier.parse("ns:foo")
    assert i.namespace == "ns"
    assert i.name == "foo"
    assert not i.is_bare


def test_parse_builtin_prefix():
    i = Identifier.parse("builtin:foo")
    assert i.is_builtin
    assert i.namespace == BUILTIN_NAMESPACE


def test_parse_strips_whitespace():
    i = Identifier.parse("  ns : foo  ")
    assert i.namespace == "ns"
    assert i.name == "foo"


def test_parse_empty_raises():
    with pytest.raises(ValueError):
        Identifier.parse("")
    with pytest.raises(ValueError):
        Identifier.parse("   ")


def test_parse_bad_format_raises():
    with pytest.raises(ValueError):
        Identifier.parse(":foo")
    with pytest.raises(ValueError):
        Identifier.parse("ns:")
    with pytest.raises(ValueError):
        Identifier.parse(":")


def test_parse_rejects_non_url_safe_names():
    """ns / name 统一走限定名字符表（空格、非 ASCII、``/`` 都不行）。"""
    for bad in ("a b", "中文", "a$b", "a/b", "a!b"):
        with pytest.raises(ValueError):
            Identifier.parse(bad)


def test_direct_construction_is_validated():
    with pytest.raises(ValueError):
        Identifier("ns", "a b")
    with pytest.raises(ValueError):
        Identifier("ns", "a:b")
    with pytest.raises(ValueError):
        Identifier("ns", "")
    # 新字符表比旧的保留字表放宽 @ / ~
    assert Identifier("ns", "a@b~c").name == "a@b~c"


def test_qualified_property():
    assert Identifier("ns", "x").qualified == "ns:x"
    assert Identifier("", "x").qualified == ":x"


def test_str_repr():
    assert str(Identifier("ns", "x")) == "ns:x"
    assert str(Identifier("", "x")) == "x"


def test_identifier_hashable():
    a = Identifier("ns", "x")
    b = Identifier("ns", "x")
    assert {a, b} == {a}


# --------------------------------------------------------------------------- #
# resolve
# --------------------------------------------------------------------------- #

def test_resolve_explicit():
    tables = {"a": {"x": 1}, "b": {"y": 2}}
    assert resolve("a:x", tables) == 1
    assert resolve("b:y", tables) == 2


def test_resolve_bare_prefers_builtin():
    tables = {"builtin": {"x": 1}, "other": {"x": 2}}
    assert resolve("x", tables) == 1


def test_resolve_bare_unique_in_other_ns():
    tables = {"builtin": {}, "other": {"x": 2}}
    assert resolve("x", tables) == 2


def test_resolve_bare_ambiguous_raises():
    tables = {"a": {"x": 1}, "b": {"x": 2}}
    with pytest.raises(IdentifierError):
        resolve("x", tables)


def test_resolve_missing_raises():
    with pytest.raises(IdentifierError):
        resolve("nope", {"builtin": {}})
    with pytest.raises(IdentifierError):
        resolve("ns:nope", {"ns": {}})


def test_resolve_accepts_identifier_object():
    tables = {"a": {"x": 1}}
    assert resolve(Identifier("a", "x"), tables) == 1


# --------------------------------------------------------------------------- #
# same_identifier：同一个名字在两处写（-f FORMAT / --override NAME、模块引用）
# --------------------------------------------------------------------------- #

def test_same_identifier_bare_equals_builtin():
    assert same_identifier("txt", "builtin:txt")
    assert same_identifier("builtin:txt", "txt")


def test_same_identifier_other_namespace_differs():
    assert not same_identifier("txt", "plug:txt")


def test_same_identifier_case_sensitive():
    assert not same_identifier("txt", "TXT")


def test_same_identifier_custom_default_namespace():
    assert same_identifier("x", "plug:x", default_namespace="plug")
    assert not same_identifier("x", "builtin:x", default_namespace="plug")


def test_same_identifier_illegal_falls_back_to_literal():
    assert same_identifier("a!b", "a!b")
    assert not same_identifier("a!b", "c")