# -*- coding: utf-8 -*-
"""插件模块在沙箱里加载：包语义、相对导入、白名单与 allow 追加。"""
from __future__ import annotations

import pytest

from src.plugin.root import PluginRoot
from src.sandbox.loader import PluginModuleLoader


def _root(tmp_path, files: dict[str, str]) -> PluginRoot:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return PluginRoot("plug", folder=tmp_path)


def _load(root: PluginRoot, *, tree=None, allow=()):
    root.set_sandbox(PluginModuleLoader(root, tree=tree or {}, allow=allow))
    return root


class TestPluginModuleLoader:
    def test_plain_module_runs(self, tmp_path):
        root = _load(_root(tmp_path, {"mod.py": "VALUE = 1\n"}))
        assert root.import_module("mod").VALUE == 1

    def test_package_and_relative_import(self, tmp_path):
        root = _load(_root(tmp_path, {
            "pkg/__init__.py": "",
            "pkg/a.py": "from . import b\nX = b.Y\n",
            "pkg/b.py": "Y = 5\n",
        }))
        assert root.import_module("pkg.a").X == 5

    def test_namespace_package(self, tmp_path):
        root = _load(_root(tmp_path, {"ns/mod.py": "V = 3\n"}))
        assert root.import_module("ns.mod").V == 3

    def test_import_from_package(self, tmp_path):
        root = _load(_root(tmp_path, {
            "pkg/__init__.py": "",
            "pkg/a.py": "from pkg import b\nX = b.Y\n",
            "pkg/b.py": "Y = 7\n",
        }))
        assert root.import_module("pkg.a").X == 7

    def test_source_is_actually_compiled_by_sandbox(self, tmp_path):
        # 沙箱编译会把 __builtins__ 当保留名拒掉：普通 import 不会。
        root = _load(_root(tmp_path, {"mod.py": "X = __builtins__\n"}))
        with pytest.raises(Exception) as exc:
            root.import_module("mod")
        assert "sandbox runtime" in str(exc.value)


class TestSandboxImports:
    def test_default_tree_allows_math(self, tmp_path):
        root = _load(
            _root(tmp_path, {"mod.py": "import math\nX = math.sqrt(4)\n"}),
            tree={"math": True})
        assert root.import_module("mod").X == 2.0

    def test_unlisted_module_rejected(self, tmp_path):
        root = _load(_root(tmp_path, {"mod.py": "import os\n"}), tree={})
        with pytest.raises(ImportError) as exc:
            root.import_module("mod")
        assert "不在 plugin.sandbox.proxied 名单" in str(exc.value)

    def test_allow_adds_module(self, tmp_path):
        root = _load(_root(tmp_path, {"mod.py": "import math\nX = math.pi\n"}),
                     tree={}, allow=["math"])
        assert root.import_module("mod").X == pytest.approx(3.14159, rel=1e-4)

    def test_allow_adds_submodule(self, tmp_path):
        root = _load(
            _root(tmp_path, {"mod.py": "import urllib.request\nX = 1\n"}),
            tree={"urllib": {"parse": True}}, allow=["urllib.request"])
        assert root.import_module("mod").X == 1

    def test_safe_list_blocks_unknown_name(self, tmp_path):
        root = _load(
            _root(tmp_path, {"mod.py": "from typing import get_type_hints\n"}),
            tree={"typing": ["Any"]})
        with pytest.raises(ImportError):
            root.import_module("mod")


class TestSandboxOff:
    def test_plain_import_when_no_sandbox(self, tmp_path):
        root = _root(tmp_path, {"mod.py": "import os\nX = os.sep\n"})
        assert root.import_module("mod").X
