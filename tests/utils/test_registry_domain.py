# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""RegistryDomain：单值 / 多值、冲突策略、裸名补齐、快照与五形态匹配。

关注点：域只做存取与匹配，不解释载荷；多值读取返回副本，改它不影响域内状态。
"""
from __future__ import annotations

import pytest

from lectora.utils.identifier import Identifier
from lectora.utils.registry_domain import RegistryDomain

#: 已按 (ns, bare) 排序，便于断言顺序稳定。
NAMES = ["builtin:a", "lgqm.halu.lu:lzjluzijie",
         "lgqm.halu.lu:sc", "sudugu:605"]


def _dom(multi: bool = False, **kw) -> RegistryDomain:
    return RegistryDomain("tag" if multi else "bundle", multi=multi, **kw)


# --------------------------------------------------------------------------- #
# 单值
# --------------------------------------------------------------------------- #

def test_unique_register_replace_by_default():
    d = _dom()
    d.register(Identifier.parse("kind"), 1)
    assert d.get("kind") == 1
    d.register(Identifier.parse("kind"), 2)
    assert d.get("builtin:kind") == 2


def test_unique_conflict_can_raise():
    d = _dom(on_conflict="error")
    d.register(Identifier.builtin("kind"), 1)
    with pytest.raises(ValueError):
        d.register(Identifier.builtin("kind"), 2)


def test_invalid_on_conflict_rejected():
    with pytest.raises(ValueError):
        RegistryDomain("x", on_conflict="ignore")


def test_bare_key_gets_default_namespace():
    d = RegistryDomain("x", default_namespace="plug")
    d.register(Identifier("", "a"), 1)
    assert d.get("plug:a") == 1
    assert d.table() == {"plug": {"a": 1}}


# --------------------------------------------------------------------------- #
# 多值
# --------------------------------------------------------------------------- #

def test_multi_appends_and_dedups():
    d = _dom(multi=True)
    a, b = Identifier.builtin("a"), Identifier.builtin("b")
    for value in (a, a, b):
        d.register(Identifier.builtin("default"), value)
    assert d.get("default") == [a, b]


def test_multi_get_returns_copy():
    d = _dom(multi=True)
    d.register(Identifier.builtin("default"), Identifier.builtin("a"))
    got = d.get("default")
    assert isinstance(got, list)
    got.append(Identifier.builtin("b"))
    assert d.get("default") == [Identifier.builtin("a")]


def test_missing_key_shapes():
    assert _dom().get("nope") is None
    assert _dom(multi=True).get("nope") == []


# --------------------------------------------------------------------------- #
# 快照 / 删除 / 清理
# --------------------------------------------------------------------------- #

def test_table_is_snapshot():
    d = _dom()
    d.register(Identifier.builtin("a"), 1)
    snap = d.table()
    snap["builtin"]["a"] = 99
    assert d.get("a") == 1


def test_unregister_and_clear():
    d = _dom()
    d.register("plug:a", 1)
    d.register("other:b", 2)
    assert d.unregister("plug:a") is True
    assert d.unregister("plug:a") is False
    assert d.keys() == [Identifier("other", "b")]
    d.clear("other")
    assert len(d) == 0
    d.register("plug:a", 1)
    d.clear()
    assert len(d) == 0


def test_items_and_len_and_contains():
    d = _dom(multi=True)
    d.register("builtin:t", Identifier.builtin("src"))
    assert len(d) == 1
    assert "t" in d and Identifier.builtin("t") in d
    assert "nope" not in d
    (ident, values), = d.items()
    assert ident == Identifier.builtin("t")
    assert values == [Identifier.builtin("src")]


# --------------------------------------------------------------------------- #
# 匹配（五形态）
# --------------------------------------------------------------------------- #

@pytest.fixture
def tags() -> RegistryDomain:
    d = _dom(multi=True)
    for name in NAMES:
        d.register(Identifier.parse(name), Identifier.builtin("src"))
    return d


def _qualified(idents) -> list[str]:
    return [i.qualified for i in idents]


def test_match_all_and_namespace_wildcards(tags):
    assert _qualified(tags.match(("*",))) == NAMES
    assert _qualified(tags.match(("lgqm.halu.lu:*",))) == NAMES[1:3]
    assert _qualified(tags.match(("*:605",))) == ["sudugu:605"]


def test_match_exact_and_bare(tags):
    assert _qualified(tags.match(("sudugu:605",))) == ["sudugu:605"]
    assert _qualified(tags.match(("605",))) == ["sudugu:605"]


def test_match_bare_prefers_builtin(tags):
    tags.register("plug:a", Identifier.builtin("src"))
    assert _qualified(tags.match(("a",))) == ["builtin:a"]


def test_match_bare_ambiguous_is_miss():
    d = _dom(multi=True)
    d.register("a:sc", Identifier.builtin("src"))
    d.register("b:sc", Identifier.builtin("src"))
    assert d.match(("sc",)) == []


def test_match_none_and_unknown(tags):
    assert _qualified(tags.match(None)) == NAMES
    assert tags.match(("nope",)) == []
