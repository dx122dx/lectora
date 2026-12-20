# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""权限声明的公共语义：占位符替换 + contribution 写范围判定。"""
from __future__ import annotations

import pytest

from lectora.utils.permissions import (contribution_write_unsafe,
                                       resolve_placeholders)

# (pattern, script ns, 是否可能授予「非本 ns」的 contribution 写权限)
_WRITE_CASES = [
    ("get://contribution/**", "plug", True),
    ("get://contribution/dynamic/**", "plug", True),
    ("get://**", "plug", True),
    ("*://**", "plug", True),
    ("get://**/new/*/plug/*", "plug", True),
    ("get://contribution/dynamic/new/source/other/*", "plug", True),
    ("get://contribution/**/list/**", "plug", True),
    ("!get://contribution/**", "plug", False),
    ("json://**", "plug", False),
    ("**://assets/**", "plug", False),
    ("get://assets/**", "plug", False),
    ("get://contribution/all/**", "plug", False),
    ("get://contribution/static/list/**", "plug", False),
    ("get://contribution/dynamic/list/**", "plug", False),
    ("get://contribution/dynamic/info/**", "plug", False),
    ("get://contribution/dynamic/new/source/plug/*", "plug", False),
    ("get://contribution/dynamic/new/*/plug/*", "plug", False),
    ("get://contribution/*/new/*/plug/*", "plug", False),
]


@pytest.mark.parametrize("pattern,ns,unsafe", _WRITE_CASES)
def test_contribution_write_unsafe(pattern, ns, unsafe):
    assert contribution_write_unsafe(pattern, ns) is unsafe


def test_write_verbs_are_pinned_by_ns_segment():
    """``new`` / ``remove`` 同一形状：ns 段固定即可，不区分动词。"""
    for verb in ("new", "remove"):
        pat = f"get://contribution/dynamic/{verb}/source/plug/*"
        assert contribution_write_unsafe(pat, "plug") is False
        assert contribution_write_unsafe(pat, "other") is True


def test_placeholders_replace_ns_and_name():
    assert resolve_placeholders(
        ("get://assets/sources/{ns}:{name}/**",), "plug", "book") == (
            "get://assets/sources/plug:book/**",)
    # {name} 为空 → 整条丢弃
    assert resolve_placeholders(("get://assets/{name}/**",), "plug", "") == ()
