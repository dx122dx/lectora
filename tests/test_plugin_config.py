# -*- coding: utf-8 -*-
"""插件配置：``data/plugins/<ns>.json`` 读写 + ``ctx.settings`` 注入。

覆盖：路径校验、不存在 → 空、返回副本、原子写往返、语法 / 形态错误、
mtime 缓存、``download_source`` 注入、``PluginContext`` 白名单。

（``plugins config`` 子命令的用例在 CLI 子命令化后追加。）
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.content.vfs import VFS
from src.core.config import ConfigError
from src.core.http import default_http
from src.module.context import ModuleContext, PluginContext
from src.pipeline.source import download_source
from src.plugin.settings import load_settings, save_settings, settings_path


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
    assert load_settings(tmp_path, "ns") == {}


def test_save_then_load_roundtrip(tmp_path: Path):
    path = save_settings(tmp_path, "ns", {"base_url": "https://x/"})
    assert path == tmp_path / "plugins" / "ns.json"
    assert json.loads(path.read_text(encoding="utf-8")) \
        == {"base_url": "https://x/"}
    assert load_settings(tmp_path, "ns") == {"base_url": "https://x/"}


def test_load_returns_copy(tmp_path: Path):
    save_settings(tmp_path, "ns", {"nest": {"k": 1}})
    first = load_settings(tmp_path, "ns")
    first["nest"]["k"] = 2
    assert load_settings(tmp_path, "ns") == {"nest": {"k": 1}}


def test_load_rejects_non_object(tmp_path: Path):
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "ns.json").write_text("[1]", encoding="utf-8")
    with pytest.raises(ConfigError, match="顶层必须是对象"):
        load_settings(tmp_path, "ns")


def test_load_rejects_broken_json(tmp_path: Path):
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "ns.json").write_text("{ not json",
                                                  encoding="utf-8")
    with pytest.raises(ConfigError, match="合法 JSON"):
        load_settings(tmp_path, "ns")


def test_save_rejects_non_object(tmp_path: Path):
    with pytest.raises(ValueError):
        save_settings(tmp_path, "ns", ["x"])       # type: ignore[arg-type]


def test_load_caches_by_signature(tmp_path: Path, monkeypatch):
    import src.plugin.settings as mod

    save_settings(tmp_path, "ns", {"a": 1})
    calls: list[str] = []
    orig = mod.read_text_smart

    def _count(name: str, data: bytes) -> str:
        calls.append(name)
        return orig(name, data)

    monkeypatch.setattr(mod, "read_text_smart", _count)
    load_settings(tmp_path, "ns")
    load_settings(tmp_path, "ns")
    assert calls == ["ns.json"]                 # 命中缓存，不重复读盘

    save_settings(tmp_path, "ns", {"a": 2})     # 写后缓存失效
    assert load_settings(tmp_path, "ns") == {"a": 2}
    assert len(calls) == 2


# --------------------------------------------------------------------------- #
# ctx.settings 注入
# --------------------------------------------------------------------------- #

def test_download_source_injects_settings(tmp_path: Path, app_env, monkeypatch):
    import src.pipeline.source as mod
    from src.core.app_context import AppContext

    app_env(data=tmp_path / "data", content=tmp_path / "content")
    save_settings(tmp_path / "data", "ns", {"base_url": "https://x/"})

    seen: dict = {}
    monkeypatch.setattr(mod, "build_steps",
                        lambda defn, registry=None: [(object(), {})])

    def fake_run(steps, ctx, initial=None):
        seen["settings"] = ctx.settings
        return None

    monkeypatch.setattr(mod, "run_steps", fake_run)
    src = {"name": "src", "namespace": "ns", "path": "Demo",
           "pipeline": [{"module": "builtin:noop", "params": {}}]}

    n_dir, n_md = download_source(src, AppContext.current().vfs)
    assert (n_dir, n_md) == (0, 0)
    assert seen["settings"] == {"base_url": "https://x/"}


def test_download_source_without_settings_file(tmp_path: Path, app_env,
                                              monkeypatch):
    import src.pipeline.source as mod
    from src.core.app_context import AppContext

    app_env(data=tmp_path / "data", content=tmp_path / "content")
    seen: dict = {}
    monkeypatch.setattr(mod, "build_steps",
                        lambda defn, registry=None: [(object(), {})])
    monkeypatch.setattr(mod, "run_steps",
                        lambda steps, ctx, initial=None:
                        seen.setdefault("settings", ctx.settings))
    src = {"name": "src", "namespace": "ns", "path": "Demo",
           "pipeline": [{"module": "builtin:noop", "params": {}}]}

    download_source(src, AppContext.current().vfs)
    assert seen["settings"] == {}


def test_plugin_context_exposes_settings_only(tmp_path: Path):
    ctx = ModuleContext(vfs=VFS(tmp_path), http=default_http(),
                        settings={"base_url": "x"})
    view = PluginContext(ctx)
    assert view.settings == {"base_url": "x"}
    with pytest.raises(AttributeError):
        _ = view.vfs                              # core 层对象仍不下发
