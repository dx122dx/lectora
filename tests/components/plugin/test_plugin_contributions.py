# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一贡献登记表：``Contribution`` / ``ContributionRegistry`` / 只读投影。

- 登记与解析（显式 ``ns:bare``、裸名「内置优先 + 插件唯一匹配」、同名歧义报错）；
- 写覆盖语义与读**快照**语义（读侧容器改了不影响登记表）；
- ``PluginRegistry`` 的只读投影与登记表**等价** —— 这是
  ``ModuleRegistry.get`` / ``Catalog.sources`` / ``Catalog.formats`` 三处消费
  点零改动的前提。
"""
from __future__ import annotations

import pytest

from lectora.components.catalog import SourceInfo
from lectora.utils.identifier import Identifier, IdentifierError
from lectora.components.module.policy import ParallelPolicy
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.module.registry import ModuleRegistry
from lectora.components.plugin.contribution import (KIND_FORMAT, KIND_MODULE, KIND_SCRIPT,
                                     KIND_SOURCE, SOURCE_BUILTIN, Contribution,
                                     ContributionRegistry, is_dynamic,
                                     source_dynamic, source_plugin)
from lectora.components.plugin.registry import PluginRegistry


def _module(name: str, *, description: str = "") -> Module:
    return Module(
        manifest=ModuleManifest(id=name, io={}, description=description,
                                parallel=ParallelPolicy(mode="raw")),
        run=lambda bundle, ctx: None,
    )


def _src(name: str, *, namespace: str = "plug") -> SourceInfo:
    return SourceInfo(id=name, namespace=namespace)


# --------------------------------------------------------------------------- #
# 登记 / 解析
# --------------------------------------------------------------------------- #

class TestContributeAndResolve:
    def test_explicit_identifier(self):
        reg = ContributionRegistry()
        reg.contribute(KIND_MODULE, Identifier("plug", "hello"),
                       _module("hello"), description="问候")
        got = reg.resolve(KIND_MODULE, "plug:hello")
        assert got.ident == Identifier("plug", "hello")
        assert got.description == "问候"
        assert got.qualified_name == "plug:hello"

    def test_resolve_accepts_identifier_object(self):
        reg = ContributionRegistry()
        reg.contribute(KIND_MODULE, Identifier("plug", "hello"), _module("hello"))
        assert reg.resolve(KIND_MODULE, Identifier("plug", "hello")).kind == \
            KIND_MODULE

    def test_bare_name_unique_across_plugins(self):
        reg = ContributionRegistry()
        reg.contribute(KIND_MODULE, Identifier("p1", "hello"), _module("hello"))
        assert reg.resolve(KIND_MODULE, "hello").ident.namespace == "p1"

    def test_bare_name_ambiguous_raises(self):
        reg = ContributionRegistry()
        reg.contribute(KIND_MODULE, Identifier("p1", "hello"), _module("hello"))
        reg.contribute(KIND_MODULE, Identifier("p2", "hello"), _module("hello"))
        with pytest.raises(IdentifierError):
            reg.resolve(KIND_MODULE, "hello")

    def test_builtin_wins_bare_lookup(self):
        reg = ContributionRegistry()
        reg.contribute(KIND_MODULE, Identifier("builtin", "hello"),
                       _module("hello"))
        reg.contribute(KIND_MODULE, Identifier("p1", "hello"), _module("hello"))
        assert reg.resolve(KIND_MODULE, "hello").ident.namespace == "builtin"

    def test_missing_raises(self):
        with pytest.raises(IdentifierError):
            ContributionRegistry().resolve(KIND_MODULE, "p1:nope")

    def test_has(self):
        reg = ContributionRegistry()
        reg.contribute(KIND_MODULE, Identifier("p1", "hello"), _module("hello"))
        assert reg.has(KIND_MODULE, "p1:hello") is True
        assert reg.has(KIND_MODULE, "p1:nope") is False
        assert reg.has(KIND_MODULE, "a:b:c") is False       # 形态非法（两个冒号）

    def test_later_contribution_overwrites(self):
        """同 ``(kind, ns, bare)`` 后写覆盖先写（插件 priority / 覆盖层靠它）。"""
        reg = ContributionRegistry()
        reg.contribute(KIND_MODULE, Identifier("p1", "hello"),
                       _module("hello"), description="旧")
        reg.contribute(KIND_MODULE, Identifier("p1", "hello"),
                       _module("hello"), description="新",
                       source=source_plugin("p1"))
        assert reg.resolve(KIND_MODULE, "p1:hello").description == "新"
        assert len(reg.list(KIND_MODULE)) == 1

    def test_same_bare_in_different_kinds_are_independent(self):
        reg = ContributionRegistry()
        reg.contribute(KIND_MODULE, Identifier("p1", "x"), _module("x"))
        reg.contribute(KIND_SOURCE, Identifier("p1", "x"), _src("x"))
        assert reg.resolve(KIND_MODULE, "p1:x").kind == KIND_MODULE
        assert reg.resolve(KIND_SOURCE, "p1:x").kind == KIND_SOURCE


# --------------------------------------------------------------------------- #
# 读侧：快照 + 稳定顺序
# --------------------------------------------------------------------------- #

class TestReadSnapshots:
    def test_list_sorted_and_filtered(self):
        reg = ContributionRegistry()
        reg.contribute(KIND_SOURCE, Identifier("p2", "b"), _src("b", namespace="p2"))
        reg.contribute(KIND_SOURCE, Identifier("p1", "a"), _src("a", namespace="p1"))
        reg.contribute(KIND_MODULE, Identifier("p1", "m"), _module("m"))
        assert [c.qualified_name for c in reg.list(KIND_SOURCE)] == [
            "p1:a", "p2:b"]
        assert [c.qualified_name
                for c in reg.list(KIND_SOURCE, namespace="p2")] == ["p2:b"]

    def test_kinds_lists_only_non_empty(self):
        reg = ContributionRegistry()
        assert reg.kinds() == ()
        reg.contribute(KIND_FORMAT, Identifier("p1", "f"), {"id": "p1:f"})
        assert reg.kinds() == (KIND_FORMAT,)

    def test_tables_is_a_snapshot(self):
        reg = ContributionRegistry()
        reg.contribute(KIND_MODULE, Identifier("p1", "hello"), _module("hello"))
        tables = reg.tables(KIND_MODULE)
        tables["p1"].clear()
        tables["p9"] = {}
        assert reg.has(KIND_MODULE, "p1:hello")

    def test_data_tables_is_a_snapshot(self):
        reg = ContributionRegistry()
        mod = _module("hello")
        reg.contribute(KIND_MODULE, Identifier("p1", "hello"), mod)
        data = reg.data_tables(KIND_MODULE)
        data["p1"]["hello"] = None
        assert reg.resolve(KIND_MODULE, "p1:hello").data is mod

    def test_empty_kind_reads_are_safe(self):
        """没有任何贡献时（最小插件）读侧不炸。"""
        reg = ContributionRegistry()
        assert reg.list(KIND_SCRIPT) == []
        assert reg.tables(KIND_SCRIPT) == {}
        assert reg.data_tables(KIND_SCRIPT) == {}


# --------------------------------------------------------------------------- #
# 只读投影
# --------------------------------------------------------------------------- #

class TestProjection:
    def test_modules_projection_shape(self):
        """``{ns: {bare: Module}}`` —— 保持 ``Identifier.resolve`` 的下钻形状。"""
        reg = PluginRegistry()
        mod = _module("hello")
        reg.contributions.contribute(KIND_MODULE, Identifier("plug", "hello"),
                                     mod)
        assert reg.modules == {"plug": {"hello": mod}}
        assert [ns for ns, _ in reg.modules.items()] == ["plug"]

    def test_sources_and_formats_projection(self):
        reg = PluginRegistry()
        src = _src("book")
        fmt = {"id": "plug:docx", "pipeline": []}
        reg.contributions.contribute(KIND_SOURCE, Identifier("plug", "book"), src)
        reg.contributions.contribute(KIND_FORMAT, Identifier("plug", "docx"), fmt)
        assert reg.sources == [src]
        assert reg.formats == [fmt]

    def test_projection_is_read_only(self):
        """投影每次访问都新建容器：改它不影响登记表（写必须走 contribute）。"""
        reg = PluginRegistry()
        reg.contributions.contribute(KIND_SOURCE, Identifier("plug", "book"),
                                     _src("book"))
        reg.sources.clear()
        reg.formats.append({"id": "x"})
        reg.modules["x"] = {}
        assert len(reg.sources) == 1
        assert reg.formats == []
        assert reg.modules == {}

    def test_module_registry_sees_contributions(self):
        """``ModuleRegistry`` 经插件投影照常解析。"""
        reg = PluginRegistry()
        mod = _module("hello")
        reg.contributions.contribute(KIND_MODULE, Identifier("plug", "hello"),
                                     mod)
        modules = ModuleRegistry(reg)
        assert modules.get("plug:hello") is mod
        assert modules.get("hello") is mod       # 裸名唯一匹配

    def test_status_and_manifests_are_plain_dicts(self):
        """诊断信息不参与贡献解析，仍是普通可写字典。"""
        reg = PluginRegistry()
        reg.status["plug"] = "ok"
        assert reg.status == {"plug": "ok"}
        assert reg.manifests == {}


class TestSourceVocabulary:
    def test_source_labels(self):
        """两层词汇与贡献 URI 对齐：静态（builtin / plugin）/ 动态（dynamic）。"""
        assert SOURCE_BUILTIN == "builtin"
        assert source_plugin("plug") == "plugin:plug"
        assert source_dynamic("plug") == "dynamic:plug"

    def test_is_dynamic(self):
        static = Contribution(kind=KIND_SOURCE, ident=Identifier("plug", "a"),
                              source=source_plugin("plug"))
        dyn = Contribution(kind=KIND_SOURCE, ident=Identifier("plug", "b"),
                           source=source_dynamic("plug"))
        builtin = Contribution(kind=KIND_MODULE,
                               ident=Identifier("builtin", "get-repo"),
                               source=SOURCE_BUILTIN)
        assert is_dynamic(dyn) is True
        assert is_dynamic(static) is False
        assert is_dynamic(builtin) is False
