# -*- coding: utf-8 -*-
"""``lgqm.huijiwiki.com:make-placeholders`` 的渲染策略测试。

插件目录名含 ``.``，不是合法 Python 包名 —— 用 ``importlib`` 从文件路径加载
（与 ``PluginRoot.import_module`` 同机制）。
"""
from __future__ import annotations

import importlib.util
import json
import logging
from pathlib import Path

import pytest

from src.content.vfs import VFS
from src.core.console import NullSink
from src.core.http import default_http
from src.core.retry import RetryPolicy
from src.core import types as B
from src.core.types import Bundle, BundleGroup
from src.module.context import ModuleContext

_PLUGIN_MOD_PATH = (
    Path(__file__).resolve().parent.parent
    / "plugins" / "lgqm.huijiwiki.com" / "modules" / "make_placeholders.py"
)


def _load():
    spec = importlib.util.spec_from_file_location(
        "_test_make_placeholders", _PLUGIN_MOD_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_mp = _load()

_PIPELINE = ["get-web", "update-library"]


def _ctx(tmp_path: Path, pipeline=None) -> ModuleContext:
    return ModuleContext(
        vfs=VFS(tmp_path / "content"), http=default_http(),
        progress=NullSink(), retry=RetryPolicy(max_times=1, delay=0.0),
        log=logging.getLogger("test.make_placeholders"),
        params={"pipeline": _PIPELINE if pipeline is None else pipeline},
    )


def _run(tmp_path: Path, recs: list, pipeline=None,
         wiki_base: str = "") -> BundleGroup:
    group = BundleGroup(
        items=[Bundle(data=r, meta={"kind": B.BUILTIN_PATH}) for r in recs],
        meta={"kind": B.BUILTIN_PATH, "wiki_base": wiki_base})
    out = _mp.MAKE_PLACEHOLDERS.run(group, _ctx(tmp_path, pipeline))
    assert isinstance(out, BundleGroup)
    return out


def test_module_loads_inside_sandbox():
    """真实插件目录 + 沙箱：模块用到的宿主 API 必须都在默认白名单里。"""
    from src.plugin.root import PluginRoot
    from src.sandbox.defaults import default_modules
    from src.sandbox.loader import PluginModuleLoader
    from src.sandbox.requires import merge_trees

    plugin_dir = _PLUGIN_MOD_PATH.parent.parent
    manifest = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    requires = (manifest.get("sandbox") or {}).get("requires") or {}
    tree, _notes = merge_trees(default_modules(), requires)

    root = PluginRoot(plugin_dir.name, folder=plugin_dir)
    root.set_sandbox(PluginModuleLoader(root, tree=tree))
    mod = root.import_module("modules.make_placeholders")

    assert mod.MAKE_PLACEHOLDERS.manifest.id == "make-placeholders"


class TestShape:
    def test_item_keys(self, tmp_path):
        out = _run(tmp_path, [{"seq": "1", "title": "甲", "link": "/wiki/甲"}],
                   wiki_base="https://x.test")
        assert out.meta["kind"] == "builtin:placeholder-meta"
        assert set(out.items[0].data) == {"pipeline", "param", "chapter"}

    def test_pipeline_passed_through(self, tmp_path):
        out = _run(tmp_path, [{"seq": "1", "title": "甲"}])
        assert out.items[0].data["pipeline"] == _PIPELINE

    def test_missing_pipeline_raises(self, tmp_path):
        with pytest.raises(ValueError):
            _run(tmp_path, [], pipeline=[])


class TestRender:
    def test_front_matter(self, tmp_path):
        out = _run(tmp_path, [{"seq": "7", "title": "甲", "author": "某人",
                               "status": "转正", "promoted": "转正",
                               "award": "奖"}])
        ch = out.items[0].data["chapter"]
        assert ch.rel == "0007"
        assert ch.meta["title"] == "甲"
        assert ch.meta["author"] == "某人"
        # 同值只出现一次：status / promoted 都是「转正」
        assert ch.meta["tags"] == ["同人", "转正", "奖"]

    def test_table_rows(self, tmp_path):
        out = _run(tmp_path, [{"seq": "1", "title": "甲", "author": "某人",
                               "words": "177.2", "award": "奖"}])
        body = out.items[0].data["chapter"].body
        assert "| 作者 | 某人 |" in body
        assert "| 字数(千字) | 177.2 |" in body
        assert "| 获得奖项 | 奖 |" in body
        assert "| 状态 | — |" in body        # 缺字段落占位符

    def test_stem_dedup(self, tmp_path):
        recs = [{"seq": "1", "title": "A"}, {"seq": "1", "title": "B"}]
        out = _run(tmp_path, recs)
        assert [b.data["chapter"].rel for b in out.items] == ["0001", "0001_2"]

    def test_non_numeric_seq_falls_back_to_index(self, tmp_path):
        out = _run(tmp_path, [{"title": "A"}, {"title": "B"}])
        assert [b.data["chapter"].rel for b in out.items] == ["0001", "0002"]


class TestLink:
    def test_relative_link_made_absolute(self, tmp_path):
        out = _run(tmp_path, [{"seq": "1", "title": "甲", "link": "/wiki/甲"}],
                   wiki_base="https://x.test")
        item = out.items[0].data
        assert item["param"] == {0: {"url": "https://x.test/wiki/甲"}}
        assert "原文链接：<https://x.test/wiki/甲>" in item["chapter"].body

    def test_no_link_keeps_param_empty(self, tmp_path):
        out = _run(tmp_path, [{"seq": "1", "title": "甲"}])
        item = out.items[0].data
        assert item["param"] == {}
        assert "原文链接" not in item["chapter"].body
