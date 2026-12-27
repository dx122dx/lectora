# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一贡献登记表：Kind 注册/归属/解析与贡献记录读写。"""
from __future__ import annotations

import pytest

from lectora.components.catalog import SourceInfo
from lectora.components.contribution import (
    SOURCE_BUILTIN, Contribution, ContributionKind,
    is_dynamic, source_dynamic, source_plugin)
from lectora.components.contribution.builtins import register_builtin_kinds
from lectora.components.contribution.registry import Contributions
from lectora.components.catalog.kinds import SOURCE_KIND
from lectora.components.module.kinds import MODULE_KIND
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.module.policy import ParallelPolicy
from lectora.components.module.registry import ModuleRegistry
from lectora.utils.identifier import Identifier, IdentifierError


def _new() -> Contributions:
    reg = Contributions()
    register_builtin_kinds(reg)
    return reg


def _module(name: str, *, description: str = "") -> Module:
    return Module(
        manifest=ModuleManifest(id=name, io={}, description=description,
                                parallel=ParallelPolicy(mode="raw")),
        run=lambda bundle, ctx: None,
    )


def _src(name: str, *, namespace: str = "plug") -> SourceInfo:
    return SourceInfo(id=name, namespace=namespace)


def _give(reg: Contributions, owner: str, kind, ident: Identifier, data,
          **kw) -> Contribution:
    with reg.transaction(owner):
        return reg.contribute(kind.id, ident, data, **kw)


class TestContributeAndResolve:
    def test_explicit_identifier(self):
        reg = _new()
        _give(reg, "plug", MODULE_KIND, Identifier("plug", "hello"),
              _module("hello"), description="问候")
        got = reg.resolve(MODULE_KIND.id, "plug:hello")
        assert got.ident == Identifier("plug", "hello")
        assert got.kind == MODULE_KIND.id
        assert got.description == "问候"
        assert got.qualified_name == "plug:hello"

    def test_resolve_accepts_identifier_object(self):
        reg = _new()
        _give(reg, "plug", MODULE_KIND, Identifier("plug", "hello"),
              _module("hello"))
        assert reg.resolve(MODULE_KIND.id,
                           Identifier("plug", "hello")).kind == MODULE_KIND.id

    def test_kind_lookup_allows_ns_omission_and_builtin_priority(self):
        reg = _new()
        assert reg.resolve_kind("pipeline.module") is MODULE_KIND
        assert reg.resolve_kind("lectora:pipeline.module") is MODULE_KIND
        other = ContributionKind(
            id=Identifier("plug", "pipeline.module"), singular="插件模块",
            parse=lambda raw, where: [], expand=lambda d, s, ns: [])
        with reg.transaction("plug"):
            reg.register_kind(other)
        assert reg.resolve_kind("pipeline.module") is MODULE_KIND
        assert reg.resolve_kind("plug:pipeline.module") is other

    def test_bare_kind_ambiguous_raises(self):
        reg = _new()
        a = ContributionKind(
            id=Identifier("p1", "same"), singular="a",
            parse=lambda raw, where: [], expand=lambda d, s, ns: [])
        b = ContributionKind(
            id=Identifier("p2", "same"), singular="b",
            parse=lambda raw, where: [], expand=lambda d, s, ns: [])
        for owner, kind in (("p1", a), ("p2", b)):
            with reg.transaction(owner):
                reg.register_kind(kind)
        with pytest.raises(IdentifierError):
            reg.resolve_kind("same")

    def test_bare_name_unique_across_plugins(self):
        reg = _new()
        _give(reg, "p1", MODULE_KIND, Identifier("p1", "hello"),
              _module("hello"))
        assert reg.resolve(MODULE_KIND.id, "hello").ident.namespace == "p1"

    def test_bare_name_ambiguous_raises(self):
        reg = _new()
        _give(reg, "p1", MODULE_KIND, Identifier("p1", "hello"),
              _module("hello"))
        _give(reg, "p2", MODULE_KIND, Identifier("p2", "hello"),
              _module("hello"))
        with pytest.raises(IdentifierError):
            reg.resolve(MODULE_KIND.id, "hello")

    def test_builtin_wins_bare_lookup(self):
        reg = _new()
        reg.contribute(MODULE_KIND.id, Identifier("lectora", "hello"),
                       _module("hello"))
        _give(reg, "p1", MODULE_KIND, Identifier("p1", "hello"),
              _module("hello"))
        assert reg.resolve(MODULE_KIND.id,
                           "hello").ident.namespace == "lectora"

    def test_missing_raises(self):
        with pytest.raises(IdentifierError):
            _new().resolve(MODULE_KIND.id, "p1:nope")

    def test_has(self):
        reg = _new()
        _give(reg, "p1", MODULE_KIND, Identifier("p1", "hello"),
              _module("hello"))
        assert reg.has(MODULE_KIND.id, "p1:hello") is True
        assert reg.has(MODULE_KIND.id, "p1:nope") is False
        assert reg.has(MODULE_KIND.id, "a:b:c") is False

    def test_later_contribution_overwrites(self):
        reg = _new()
        with reg.transaction("p1"):
            reg.contribute(MODULE_KIND.id, Identifier("p1", "hello"),
                           _module("hello"), description="旧")
            reg.contribute(MODULE_KIND.id, Identifier("p1", "hello"),
                           _module("hello"), description="新",
                           source=source_plugin("p1"))
        assert reg.resolve(MODULE_KIND.id, "p1:hello").description == "新"
        assert len([c for c in reg.list(MODULE_KIND.id)
                    if c.ident.namespace == "p1"]) == 1

    def test_unique_kind_duplicate_raises(self):
        from lectora.components.cli.kinds import COMMAND_KIND

        reg = _new()
        assert COMMAND_KIND.unique is True
        with reg.transaction("p1"):
            reg.contribute(COMMAND_KIND.id, Identifier("p1", "cmd"), object())
            with pytest.raises(ValueError, match="重复"):
                reg.contribute(COMMAND_KIND.id, Identifier("p1", "cmd"), object())

    def test_same_bare_in_different_kinds_are_independent(self):
        reg = _new()
        with reg.transaction("p1"):
            reg.contribute(MODULE_KIND.id, Identifier("p1", "x"), _module("x"))
            reg.contribute(SOURCE_KIND.id, Identifier("p1", "x"), _src("x"))
        assert reg.resolve(MODULE_KIND.id, "p1:x").kind == MODULE_KIND.id
        assert reg.resolve(SOURCE_KIND.id, "p1:x").kind == SOURCE_KIND.id


class TestOwnershipAndTransactions:
    def test_no_scope_only_allows_builtin_namespace(self):
        reg = _new()
        with pytest.raises(ValueError, match="归属"):
            reg.contribute(MODULE_KIND.id, Identifier("plug", "x"),
                           _module("x"))

    def test_kind_registration_limited_to_owner_namespace(self):
        reg = _new()
        kind = ContributionKind(
            id=Identifier("other", "k"), singular="k",
            parse=lambda raw, where: [], expand=lambda d, s, ns: [])
        with pytest.raises(ValueError, match="归属"):
            with reg.transaction("plug"):
                reg.register_kind(kind)

    def test_duplicate_kind_raises(self):
        reg = _new()
        with pytest.raises(ValueError, match="重复注册"):
            reg.register_builtin_kind(MODULE_KIND)

    def test_transaction_rolls_back_kind_and_records(self):
        reg = _new()
        kind = ContributionKind(
            id=Identifier("plug", "custom"), singular="插件类别",
            parse=lambda raw, where: [], expand=lambda d, s, ns: [])
        with pytest.raises(RuntimeError):
            with reg.transaction("plug"):
                reg.register_kind(kind)
                reg.contribute(kind.id, Identifier("plug", "x"), {"a": 1})
                reg.contribute(MODULE_KIND.id, Identifier("plug", "m"),
                               _module("m"))
                raise RuntimeError("boom")
        assert not reg.has_kind("plug:custom")
        assert not reg.has(MODULE_KIND.id, "plug:m")

    def test_transaction_restores_overwritten_record(self):
        reg = _new()
        with reg.transaction("plug"):
            reg.contribute(MODULE_KIND.id, Identifier("plug", "m"),
                           _module("m"), description="旧")
        with pytest.raises(RuntimeError):
            with reg.transaction("plug"):
                reg.contribute(MODULE_KIND.id, Identifier("plug", "m"),
                               _module("m"), description="新")
                raise RuntimeError("boom")
        assert reg.resolve(MODULE_KIND.id, "plug:m").description == "旧"


class TestReadSnapshots:
    def test_list_sorted_and_filtered(self):
        reg = _new()
        _give(reg, "p2", SOURCE_KIND, Identifier("p2", "b"),
              _src("b", namespace="p2"))
        _give(reg, "p1", SOURCE_KIND, Identifier("p1", "a"),
              _src("a", namespace="p1"))
        _give(reg, "p1", MODULE_KIND, Identifier("p1", "m"), _module("m"))
        assert [c.qualified_name for c in reg.list(SOURCE_KIND.id)] == [
            "p1:a", "p2:b"]
        assert [c.qualified_name
                for c in reg.list(SOURCE_KIND.id, namespace="p2")] == ["p2:b"]

    def test_kinds_lists_non_empty_including_builtin_module(self):
        reg = _new()
        assert reg.kinds() == (MODULE_KIND.id,)
        with reg.transaction("p1"):
            reg.contribute(SOURCE_KIND.id, Identifier("p1", "s"), _src("s"))
        assert reg.kinds() == (MODULE_KIND.id, SOURCE_KIND.id)

    def test_tables_is_a_snapshot(self):
        reg = _new()
        _give(reg, "p1", MODULE_KIND, Identifier("p1", "hello"),
              _module("hello"))
        tables = reg.tables(MODULE_KIND.id)
        tables["p1"].clear()
        tables["p9"] = {}
        assert reg.has(MODULE_KIND.id, "p1:hello")

    def test_data_tables_is_a_snapshot(self):
        reg = _new()
        mod = _module("hello")
        _give(reg, "p1", MODULE_KIND, Identifier("p1", "hello"), mod)
        data = reg.data_tables(MODULE_KIND.id)
        data["p1"]["hello"] = None
        assert reg.resolve(MODULE_KIND.id, "p1:hello").data is mod

    def test_empty_kind_reads_are_safe(self):
        from lectora.components.plugin.script_kind import SCRIPT_KIND

        reg = _new()
        assert reg.list(SCRIPT_KIND.id) == []
        assert reg.tables(SCRIPT_KIND.id) == {}
        assert reg.data_tables(SCRIPT_KIND.id) == {}


class TestModuleRegistryIntegration:
    def test_module_registry_sees_contributions(self):
        reg = _new()
        mod = _module("hello")
        _give(reg, "plug", MODULE_KIND, Identifier("plug", "hello"), mod)
        modules = ModuleRegistry(reg)
        assert modules.get("plug:hello") is mod
        assert modules.get("hello") is mod

    def test_builtin_modules_are_lazy_records(self):
        reg = _new()
        assert reg.resolve(MODULE_KIND.id, "lectora:update-library").source \
            == SOURCE_BUILTIN
        assert reg.resolve(MODULE_KIND.id, "update-library").ident.namespace \
            == "lectora"


class TestSourceVocabulary:
    def test_source_labels(self):
        assert SOURCE_BUILTIN == "lectora"
        assert source_plugin("plug") == "plugin:plug"
        assert source_dynamic("plug") == "dynamic:plug"

    def test_is_dynamic(self):
        static = Contribution(kind=SOURCE_KIND.id,
                              ident=Identifier("plug", "a"),
                              source=source_plugin("plug"))
        dyn = Contribution(kind=SOURCE_KIND.id,
                           ident=Identifier("plug", "b"),
                           source=source_dynamic("plug"))
        builtin = Contribution(kind=MODULE_KIND.id,
                               ident=Identifier("lectora", "get-repo"),
                               source=SOURCE_BUILTIN)
        assert is_dynamic(dyn) is True
        assert is_dynamic(static) is False
        assert is_dynamic(builtin) is False
