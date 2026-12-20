# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件配置：``data/plugins/<ns>/config.json`` 读写 + ``ctx.settings`` 注入。"""
from __future__ import annotations
from lectora.core.session import Session

import json
from pathlib import Path

import pytest

from lectora.components.content.vfs import VFS
from lectora.components.config import ConfigError
from lectora.utils.http import default_http
from tests.support import make_registry
from lectora.components.module.context import ModuleContext, PluginContext
from lectora.components.pipeline.source import SourceSpec, download_source
from lectora.components.plugin.settings import (PluginSettingsStore,
                                                settings_path)
from lectora.utils.dotkeys import dot_get, dot_parts, dot_set, dot_unset
from lectora.utils.sentinels import MISSING
from lectora.components.content.component import LibraryComponent


# --------------------------------------------------------------------------- #
# 读写
# --------------------------------------------------------------------------- #

def test_settings_path_rejects_bad_ns(tmp_path: Path):
    with pytest.raises(ValueError):
        settings_path(tmp_path, "")
    with pytest.raises(ValueError):
        settings_path(tmp_path, "../evil")
    with pytest.raises(ValueError):
        settings_path(tmp_path, "a/b")


def test_load_missing_is_empty(tmp_path: Path):
    assert PluginSettingsStore(tmp_path).load("ns") == {}


def test_save_then_load_roundtrip(tmp_path: Path):
    path = PluginSettingsStore(tmp_path).save("ns", {"base_url": "https://x/"})
    assert path == tmp_path / "plugins" / "ns" / "config.json"
    assert json.loads(path.read_text(encoding="utf-8")) \
        == {"base_url": "https://x/"}
    assert PluginSettingsStore(tmp_path).load("ns") == {"base_url": "https://x/"}


def test_load_returns_copy(tmp_path: Path):
    PluginSettingsStore(tmp_path).save("ns", {"nest": {"k": 1}})
    first = PluginSettingsStore(tmp_path).load("ns")
    first["nest"]["k"] = 2
    assert PluginSettingsStore(tmp_path).load("ns") == {"nest": {"k": 1}}


def _write_config(tmp_path: Path, text: str) -> Path:
    """直接写进新布局的配置文件（绕过 save_settings 的形态校验）。"""
    p = tmp_path / "plugins" / "ns" / "config.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_load_rejects_non_object(tmp_path: Path):
    _write_config(tmp_path, "[1]")
    with pytest.raises(ConfigError, match="顶层必须是对象"):
        PluginSettingsStore(tmp_path).load("ns")


def test_load_rejects_broken_json(tmp_path: Path):
    _write_config(tmp_path, "{ not json")
    with pytest.raises(ConfigError, match="合法 JSON"):
        PluginSettingsStore(tmp_path).load("ns")


def test_save_rejects_non_object(tmp_path: Path):
    with pytest.raises(ValueError):
        PluginSettingsStore(tmp_path).save("ns", ["x"])       # type: ignore[arg-type]


def test_load_caches_by_signature(tmp_path: Path, monkeypatch):
    import lectora.components.plugin.settings as mod

    store = PluginSettingsStore(tmp_path)
    store.save("ns", {"a": 1})
    calls: list[str] = []
    orig = mod.read_text_smart

    def _count(name: str, data: bytes) -> str:
        calls.append(name)
        return orig(name, data)

    monkeypatch.setattr(mod, "read_text_smart", _count)
    store.load("ns")
    store.load("ns")
    assert calls == ["config.json"]             # 命中缓存，不重复读盘

    store.save("ns", {"a": 2})                  # 写后缓存失效
    assert store.load("ns") == {"a": 2}
    assert len(calls) == 2


# --------------------------------------------------------------------------- #
# 旧布局一次性搬迁
# --------------------------------------------------------------------------- #

class TestLegacyMigration:
    """``data/plugins/<ns>.json`` → ``data/plugins/<ns>/config.json``。

    布局改成「一插件一目录」后，旧文件不再出现在任何读取路径里 —— 不搬等于**静默
    丢配置**（用户会以为设置被重置），所以必须有这一步，并且只搬一次。
    """

    @staticmethod
    def _legacy(tmp_path: Path, data: dict) -> Path:
        p = tmp_path / "plugins" / "ns.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p

    def test_moves_and_preserves_content(self, tmp_path: Path):
        legacy = self._legacy(tmp_path, {"base_url": "https://x/"})
        assert PluginSettingsStore(tmp_path).load("ns") == {"base_url": "https://x/"}
        new = tmp_path / "plugins" / "ns" / "config.json"
        assert json.loads(new.read_text(encoding="utf-8")) == {
            "base_url": "https://x/"}
        assert not legacy.exists()                  # 搬走，不留两份

    def test_new_layout_wins_when_both_exist(self, tmp_path: Path):
        """两边都在 → 新布局优先，且**不动**旧文件（只补缺）。"""
        legacy = self._legacy(tmp_path, {"old": True})
        PluginSettingsStore(tmp_path).save("ns", {"new": True})
        assert PluginSettingsStore(tmp_path).load("ns") == {"new": True}
        assert legacy.is_file()

    def test_no_legacy_is_noop(self, tmp_path: Path):
        assert PluginSettingsStore(tmp_path).load("ns") == {}
        assert not (tmp_path / "plugins").exists()

    def test_idempotent(self, tmp_path: Path):
        self._legacy(tmp_path, {"a": 1})
        assert PluginSettingsStore(tmp_path).load("ns") == {"a": 1}
        assert PluginSettingsStore(tmp_path).load("ns") == {"a": 1}
        assert not (tmp_path / "plugins" / "ns.json").exists()

    def test_moved_file_is_cached_normally(self, tmp_path: Path, monkeypatch):
        """搬迁后走的还是新路径的 mtime 缓存（不为了搬迁破缓存）。"""
        import lectora.components.plugin.settings as mod

        self._legacy(tmp_path, {"a": 1})
        calls: list[str] = []
        orig = mod.read_text_smart
        monkeypatch.setattr(
            mod, "read_text_smart",
            lambda name, data: (calls.append(name), orig(name, data))[1])
        store = PluginSettingsStore(tmp_path)
        store.load("ns")
        store.load("ns")
        assert calls == ["config.json"]


# --------------------------------------------------------------------------- #
# -cplugin:<ns>:<key>=<v>：本次运行覆盖
# --------------------------------------------------------------------------- #

class TestCliOverrides:
    """命令行临时覆盖：不落盘、优先级最高、不污染缓存与写路径。

    解析与装配在 ``cli/_reserved.py`` + ``cli/_main.py``（解析用例见
    ``tests/test_cli_reserved_args.py``）；这里只钉数据层语义。
    """

    def test_cli_wins_over_file(self, tmp_path: Path):
        store = PluginSettingsStore(tmp_path)
        store.save("ns", {"base_url": "file://", "keep": 1})
        store.set_overrides({"ns": {"base_url": "cli://"}})
        assert store.load("ns") == {"base_url": "cli://", "keep": 1}

    def test_dot_key_nests(self, tmp_path: Path):
        store = PluginSettingsStore(tmp_path, overrides={"ns": {"http.timeout": 5}})
        assert store.load("ns") == {"http": {"timeout": 5}}

    def test_without_overrides_is_file_only(self, tmp_path: Path):
        """``plugins config`` 的读写走这条 —— 否则临时覆盖会被固化进盘。"""
        store = PluginSettingsStore(tmp_path)
        store.save("ns", {"a": 1})
        store.set_overrides({"ns": {"a": 2}})
        assert store.load("ns", with_overrides=False) == {"a": 1}
        assert store.load("ns") == {"a": 2}

    def test_not_persisted(self, tmp_path: Path):
        store = PluginSettingsStore(tmp_path, overrides={"ns": {"a": 2}})
        assert store.load("ns") == {"a": 2}
        assert not settings_path(tmp_path, "ns").exists()   # 一个字节都没写
        assert store.overrides("ns") == {"a": 2}

    def test_cache_not_polluted(self, tmp_path: Path, monkeypatch):
        """覆盖不进 mtime 缓存：装配前后读到的**文件**内容一致，且不重复读盘。"""
        import lectora.components.plugin.settings as mod

        store = PluginSettingsStore(tmp_path)
        store.save("ns", {"a": 1})
        calls: list[str] = []
        orig = mod.read_text_smart
        monkeypatch.setattr(
            mod, "read_text_smart",
            lambda name, data: (calls.append(name), orig(name, data))[1])
        assert store.load("ns", with_overrides=False) == {"a": 1}
        store.set_overrides({"ns": {"a": 2}})
        assert store.load("ns", with_overrides=False) == {"a": 1}
        assert store.load("ns") == {"a": 2}
        assert len(calls) == 1                     # 命中缓存，没有第二次读盘

    def test_other_ns_untouched(self, tmp_path: Path):
        store = PluginSettingsStore(tmp_path, overrides={"other": {"a": 2}})
        assert store.load("ns") == {}

    def test_reset(self, tmp_path: Path):
        store = PluginSettingsStore(tmp_path, overrides={"ns": {"a": 2}})
        store.set_overrides(None)
        assert store.load("ns") == {}
        assert store.overrides("ns") == {}


class TestDotHelpers:
    """dot 键语义下移到数据层：``plugins config`` 与 ``-cplugin:`` 共用一份。"""

    def test_set_get_unset(self):
        data: dict = {}
        dot_set(data, "a.b.c", 1)
        assert data == {"a": {"b": {"c": 1}}}
        assert dot_get(data, "a.b.c") == 1
        assert dot_get(data, "a.x") is MISSING
        assert dot_unset(data, "a.b.c") is True
        assert dot_unset(data, "a.b.c") is False
        assert data == {"a": {"b": {}}}

    def test_set_overwrites_non_dict(self):
        data = {"a": 1}
        dot_set(data, "a.b", 2)
        assert data == {"a": {"b": 2}}

    def test_empty_key_rejected(self):
        with pytest.raises(ValueError):
            dot_parts("")
        with pytest.raises(ValueError):
            dot_get({}, "  ")


# --------------------------------------------------------------------------- #
# ctx.settings 注入
# --------------------------------------------------------------------------- #

def test_download_source_injects_settings(tmp_path: Path, app_env, monkeypatch,
                                          cli_token):
    import lectora.components.pipeline.source as mod
    
    app_env(data=tmp_path / "data", content=tmp_path / "content")
    PluginSettingsStore(tmp_path / "data").save("ns", {"base_url": "https://x/"})

    seen: dict = {}
    monkeypatch.setattr(mod, "build_steps",
                        lambda defn, modules=None: [(object(), {})])

    def fake_run(steps, ctx, initial=None, *, cancel=None, jobs=0):
        seen["settings"] = ctx.settings
        return None

    monkeypatch.setattr(mod, "run_steps", fake_run)
    src: SourceSpec = {"id": "src", "name": "src", "namespace": "ns",
                       "path": "Demo",
                       "pipeline": [{"module": "builtin:noop", "params": {}}]}

    n_dir, n_md = download_source(src, Session.current().get[LibraryComponent]().vfs,
                                 parent_token=cli_token)
    assert (n_dir, n_md) == (0, 0)
    assert seen["settings"] == {"base_url": "https://x/"}


def test_download_source_without_settings_file(tmp_path: Path, app_env,
                                              monkeypatch, cli_token):
    import lectora.components.pipeline.source as mod
    
    app_env(data=tmp_path / "data", content=tmp_path / "content")
    seen: dict = {}
    monkeypatch.setattr(mod, "build_steps",
                        lambda defn, modules=None: [(object(), {})])
    monkeypatch.setattr(mod, "run_steps",
                        lambda steps, ctx, initial=None, cancel=None, jobs=0:
                        seen.setdefault("settings", ctx.settings))
    src: SourceSpec = {"id": "src", "name": "src", "namespace": "ns",
                       "path": "Demo",
                       "pipeline": [{"module": "builtin:noop", "params": {}}]}

    download_source(src, Session.current().get[LibraryComponent]().vfs, parent_token=cli_token)
    assert seen["settings"] == {}


def test_plugin_context_exposes_settings_only(tmp_path: Path):
    ctx = ModuleContext(vfs=VFS(tmp_path), http=default_http(),
                        registry=make_registry(),
                        settings={"base_url": "x"})
    view = PluginContext(ctx)
    assert view.settings == {"base_url": "x"}
    with pytest.raises(AttributeError):
        _ = view.vfs                              # core 层对象仍不下发
