# -*- coding: utf-8 -*-
"""插件模块加载隔离与单例（审计 §3.5）。

- **同名顶层包隔离**：不同插件都用 ``modules/`` 时互不污染；
- **每插件单例**：同一插件的多个 ref 必须复用同一批模块对象 ——
  否则 ``modules.common`` 这种共享模块会被执行多份，节流表 / 锁 /
  缓存等模块级状态全部分裂。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from src.plugin.manifest import SUPPORTED_API_VERSIONS, parse_manifest
from src.plugin.root import PluginRoot


def _write(rel: Path, text: str) -> None:
    rel.parent.mkdir(parents=True, exist_ok=True)
    rel.write_text(text, encoding="utf-8")


def _make_plugin(folder: Path, *, marker: str = "x") -> Path:
    """造一个最小插件：``modules/{__init__,common,a,b}.py``。"""
    _write(folder / "plugin.json", json.dumps({
        "name": folder.name, "version": "0.1.0", "api_version": 1,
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
        assert a.common is b.common            # 旧实现：两份独立副本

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


class TestManifestEnabledBool:
    def test_quoted_false_is_disabled(self, tmp_path):
        folder = tmp_path / "plug"
        _write(folder / "plugin.json", json.dumps({
            "name": "plug", "version": "0.1.0",
            "api_version": SUPPORTED_API_VERSIONS[0],
            "enabled": "false",
        }))
        m = parse_manifest(PluginRoot("plug", folder=folder))
        assert m.enabled is False

    def test_real_bool_untouched(self, tmp_path):
        folder = tmp_path / "plug"
        _write(folder / "plugin.json", json.dumps({
            "name": "plug", "version": "0.1.0",
            "api_version": SUPPORTED_API_VERSIONS[0],
            "enabled": True,
        }))
        m = parse_manifest(PluginRoot("plug", folder=folder))
        assert m.enabled is True
