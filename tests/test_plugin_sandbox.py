# -*- coding: utf-8 -*-
"""插件模块在沙箱里加载：包语义、相对导入、白名单、requires 合并与真实插件。"""
from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from src.core.pathjail import make_jail
from src.plugin.root import PluginRoot
from src.sandbox.defaults import default_modules
from src.sandbox.loader import PluginModuleLoader
from src.sandbox.requires import merge_trees


def _root(tmp_path, files: dict[str, str]) -> PluginRoot:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return PluginRoot("plug", folder=tmp_path)


def _load(root: PluginRoot, *, tree=None):
    root.set_sandbox(PluginModuleLoader(root, tree=tree or {}))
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
            tree={"math": ["sqrt"]})
        assert root.import_module("mod").X == 2.0

    def test_unlisted_module_rejected(self, tmp_path):
        root = _load(_root(tmp_path, {"mod.py": "import os\n"}), tree={})
        with pytest.raises(ImportError) as exc:
            root.import_module("mod")
        assert "不在 sandbox.proxied 名单" in str(exc.value)

    def test_requires_adds_module(self, tmp_path):
        tree, _notes = merge_trees({}, {"math": ["pi"]})
        root = _load(_root(tmp_path, {"mod.py": "import math\nX = math.pi\n"}),
                     tree=tree)
        assert root.import_module("mod").X == pytest.approx(3.14159, rel=1e-4)

    def test_requires_adds_submodule(self, tmp_path):
        tree, _notes = merge_trees({"urllib": {"parse": "__safe__"}},
                                   {"urllib": {"request": "__safe__"}})
        root = _load(
            _root(tmp_path, {"mod.py": "import urllib.request\nX = 1\n"}),
            tree=tree)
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


# --------------------------------------------------------------------------- #
# 仓库自带插件：默认名单 + 各自 sandbox.requires 下能加载并跑通关键路径
# --------------------------------------------------------------------------- #

_PLUGINS = Path(__file__).resolve().parent.parent / "plugins"


def _installed(name: str) -> PluginRoot:
    """按 ``plugin.json`` 的 ``sandbox.requires`` 装好沙箱的插件根。"""
    manifest = json.loads(
        (_PLUGINS / name / "plugin.json").read_text(encoding="utf-8"))
    requires = (manifest.get("sandbox") or {}).get("requires") or {}
    tree, _notes = merge_trees(default_modules(), requires)
    root = PluginRoot(name, folder=_PLUGINS / name)
    root.set_sandbox(PluginModuleLoader(root, tree=tree))
    return root


class _Assets:
    """插件读的 assets 面：网址缓存为空。"""

    def field(self, *_args):
        return []


class _Ctx:
    """``SiteResolver`` 需要的最小上下文（不联网）。"""

    settings: dict = {}

    def __init__(self) -> None:
        self.reader = types.SimpleNamespace(assets=_Assets())
        self.logs: list[str] = []

    def log(self, msg: str) -> None:
        self.logs.append(msg)


class TestBundledPluginsInSandbox:
    def test_sudugu_site_resolver_builds(self):
        common = _installed("sudugu").import_module("modules.common")
        resolver = common.SiteResolver(_Ctx())
        assert resolver.base == ""
        assert resolver.origins()[-1] == common.BASE_URL

    def test_sudugu_cover_uri_written(self):
        txt = _installed("sudugu").import_module("modules.txt")
        chapter = txt.build_index({"title": "书",
                                   "cover": "https://cdn.example/c.jpg"})
        assert chapter.title == "书"
        assert ("url-bases://assets/local/plugins/sudugu/urls.json$urls"
                "?path=c.jpg") in chapter.body

    def test_sudugu_handoff_streams_into_jail(self, tmp_path):
        """交接走受限路径的流式写入：插件不碰缓存区的真实位置。"""
        txt = _installed("sudugu").import_module("modules.txt")
        src = tmp_path / "part-0001.txt"
        src.write_bytes(b"data" * 100)
        jail = make_jail(tmp_path)
        ctx = types.SimpleNamespace(reader=types.SimpleNamespace(
            assets=types.SimpleNamespace(get=lambda _uri: src.open("rb"))))
        txt._handoff(ctx, "cache/part-0001.txt", jail / "handoff.txt")
        assert (jail / "handoff.txt").read_bytes() == b"data" * 100

    def test_halu_pick_content_normalizes(self):
        pick = _installed("lgqm.halu.lu").import_module("modules.pick_content")
        text = ("---\ntitle: T\nzid: 7\n---\n\n正文 ![x](/img/a.png)\n")
        got = pick._normalize(text, "s", "halu:s1")
        head = got.split("---")[1]
        assert "title: T" in head
        assert "extra:" in head
        assert ("url-bases://assets/sources/halu:s1/@halu.image_bases"
                "?path=img/a.png") in got
