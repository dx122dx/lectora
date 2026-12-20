# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件模块加载隔离与单例。

- **同名顶层包隔离**：不同插件都用 ``modules/`` 时互不污染；
- **每插件单例**：同一插件的多个 ref 必须复用同一批模块对象 ——
  否则 ``modules.common`` 这种共享模块会被执行多份，节流表 / 锁 /
  缓存等模块级状态全部分裂；
- **跨顶层包共享**：插件内部的 ``from modules import common``（如
  ``scripts/x.py`` 引 ``modules/``）也必须拿到同一批对象，并且窗口内
  牵进来的模块不得泄漏到 ``sys.modules``。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from lectora.components.plugin.manifest import SUPPORTED_API_VERSIONS, parse_manifest
from lectora.components.plugin.root import PluginRoot


def _write(rel: Path, text: str) -> None:
    rel.parent.mkdir(parents=True, exist_ok=True)
    rel.write_text(text, encoding="utf-8")


def _make_plugin(folder: Path, *, marker: str = "x") -> Path:
    """造一个最小插件：``modules/{__init__,common,a,b}.py``。"""
    _write(folder / "plugin.json", json.dumps({
        "id": folder.name, "version": "0.1.0", "api_version": 2,
    }))
    mod = folder / "modules"
    _write(mod / "__init__.py", "")
    _write(mod / "common.py", f"marker = {marker!r}\nstate = {{'n': 0}}\n")
    _write(mod / "a.py", "from . import common\n")
    _write(mod / "b.py", "from . import common\n")
    return folder


class TestSharedNamespace:
    def test_same_plugin_reuses_module_objects(self, tmp_path):
        root = PluginRoot("plug", folder=_make_plugin(tmp_path / "plug"))
        a = root.import_module("modules.a")
        b = root.import_module("modules.b")
        assert a.common is b.common            # 不允许两份独立副本

    def test_shared_state_survives_second_load(self, tmp_path):
        """第一个 ref 改的模块级状态，第二个 ref 必须看得到。"""
        root = PluginRoot("plug", folder=_make_plugin(tmp_path / "plug"))
        a = root.import_module("modules.a")
        a.common.state["n"] = 7
        b = root.import_module("modules.b")
        assert b.common.state["n"] == 7

    def test_module_not_left_in_sys_modules(self, tmp_path):
        root = PluginRoot("plug", folder=_make_plugin(tmp_path / "plug"))
        root.import_module("modules.a")
        assert "modules" not in sys.modules
        assert "modules.common" not in sys.modules


class TestCrossPluginIsolation:
    def test_same_top_pkg_not_shared_across_plugins(self, tmp_path):
        r1 = PluginRoot("p1", folder=_make_plugin(tmp_path / "p1", marker="one"))
        r2 = PluginRoot("p2", folder=_make_plugin(tmp_path / "p2", marker="two"))
        a1 = r1.import_module("modules.a")
        a2 = r2.import_module("modules.a")
        assert a1.common is not a2.common
        assert a1.common.marker == "one"
        assert a2.common.marker == "two"

    def test_loading_other_plugin_keeps_first_alive(self, tmp_path):
        r1 = PluginRoot("p1", folder=_make_plugin(tmp_path / "p1", marker="one"))
        r2 = PluginRoot("p2", folder=_make_plugin(tmp_path / "p2", marker="two"))
        a1 = r1.import_module("modules.a")
        a1.common.state["n"] = 3
        r2.import_module("modules.a")
        assert a1.common.state["n"] == 3
        assert r1.import_module("modules.b").common is a1.common


class TestCrossTopPackageSharing:
    """插件内部的**跨顶层包** import（``scripts/`` 引 ``modules/``）。

    若按 ``(entry, top_pkg)`` 分桶：``scripts.add`` 的窗口只认领 ``scripts*``，
    于是 ``from modules import common`` 会导入**第二份** ``modules``（模块级状态
    分裂），并且新导入的 ``modules.*`` 会被留在 ``sys.modules`` 里泄漏出插件
    命名空间。
    """

    @staticmethod
    def _make(folder: Path, *, marker: str = "x") -> Path:
        _write(folder / "modules" / "__init__.py", "")
        _write(folder / "modules" / "common.py",
               f"marker = {marker!r}\nstate = {{'n': 0}}\n")
        _write(folder / "scripts" / "__init__.py", "")
        _write(folder / "scripts" / "add.py",
               "from modules import common\nborrowed = common\n")
        return folder

    def test_borrowed_module_is_the_same_object(self, tmp_path):
        root = PluginRoot("plug", folder=self._make(tmp_path / "plug"))
        direct = root.import_module("modules.common")
        add = root.import_module("scripts.add")
        assert add.borrowed is direct

    def test_shared_state_visible_across_top_packages(self, tmp_path):
        root = PluginRoot("plug", folder=self._make(tmp_path / "plug"))
        direct = root.import_module("modules.common")
        direct.state["n"] = 5
        assert root.import_module("scripts.add").borrowed.state["n"] == 5

    def test_reverse_order_shares_too(self, tmp_path):
        """先经 ``scripts`` 牵进 ``modules``，再由 ref 直取 —— 同一份。"""
        root = PluginRoot("plug", folder=self._make(tmp_path / "plug"))
        add = root.import_module("scripts.add")
        add.borrowed.state["n"] = 9
        assert root.import_module("modules.common").state["n"] == 9

    @pytest.mark.parametrize("dotted", ["modules.common", "scripts.add"])
    def test_nothing_leaks_whichever_entry(self, tmp_path, dotted):
        """不论从哪个顶层包进窗口，牵进来的模块都不能留在全局表。"""
        root = PluginRoot("plug", folder=self._make(tmp_path / "plug"))
        root.import_module(dotted)
        for key in ("modules", "modules.common", "scripts", "scripts.add"):
            assert key not in sys.modules, key

    def test_cross_plugin_still_isolated(self, tmp_path):
        """跨顶层包共享只在**同一插件内**成立，插件之间仍互不污染。"""
        r1 = PluginRoot("p1", folder=self._make(tmp_path / "p1", marker="one"))
        r2 = PluginRoot("p2", folder=self._make(tmp_path / "p2", marker="two"))
        b1 = r1.import_module("scripts.add").borrowed
        b2 = r2.import_module("scripts.add").borrowed
        assert b1 is not b2
        assert (b1.marker, b2.marker) == ("one", "two")


class TestManifestEnabledBool:
    def test_quoted_false_is_disabled(self, tmp_path):
        folder = tmp_path / "plug"
        _write(folder / "plugin.json", json.dumps({
            "id": "plug", "version": "0.1.0",
            "api_version": SUPPORTED_API_VERSIONS[0],
            "enabled": "false",
        }))
        m = parse_manifest(PluginRoot("plug", folder=folder))
        assert m.enabled is False

    def test_real_bool_untouched(self, tmp_path):
        folder = tmp_path / "plug"
        _write(folder / "plugin.json", json.dumps({
            "id": "plug", "version": "0.1.0",
            "api_version": SUPPORTED_API_VERSIONS[0],
            "enabled": True,
        }))
        m = parse_manifest(PluginRoot("plug", folder=folder))
        assert m.enabled is True
