# -*- coding: utf-8 -*-
"""插件配置：``data/plugins/<ns>/config.json`` 读写 + ``ctx.settings`` 注入。

覆盖：路径校验、不存在 → 空、返回副本、原子写往返、语法 / 形态错误、
mtime 缓存、旧布局一次性搬迁、``download_source`` 注入、``PluginContext`` 白名单。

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
    assert path == tmp_path / "plugins" / "ns" / "config.json"
    assert json.loads(path.read_text(encoding="utf-8")) \
        == {"base_url": "https://x/"}
    assert load_settings(tmp_path, "ns") == {"base_url": "https://x/"}


def test_load_returns_copy(tmp_path: Path):
    save_settings(tmp_path, "ns", {"nest": {"k": 1}})
    first = load_settings(tmp_path, "ns")
    first["nest"]["k"] = 2
    assert load_settings(tmp_path, "ns") == {"nest": {"k": 1}}


def _write_config(tmp_path: Path, text: str) -> Path:
    """直接写进新布局的配置文件（绕过 save_settings 的形态校验）。"""
    p = tmp_path / "plugins" / "ns" / "config.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_load_rejects_non_object(tmp_path: Path):
    _write_config(tmp_path, "[1]")
    with pytest.raises(ConfigError, match="顶层必须是对象"):
        load_settings(tmp_path, "ns")


def test_load_rejects_broken_json(tmp_path: Path):
    _write_config(tmp_path, "{ not json")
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
    assert calls == ["config.json"]             # 命中缓存，不重复读盘

    save_settings(tmp_path, "ns", {"a": 2})     # 写后缓存失效
    assert load_settings(tmp_path, "ns") == {"a": 2}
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
        assert load_settings(tmp_path, "ns") == {"base_url": "https://x/"}
        new = tmp_path / "plugins" / "ns" / "config.json"
        assert json.loads(new.read_text(encoding="utf-8")) == {
            "base_url": "https://x/"}
        assert not legacy.exists()                  # 搬走，不留两份

    def test_new_layout_wins_when_both_exist(self, tmp_path: Path):
        """两边都在 → 新布局优先，且**不动**旧文件（只补缺）。"""
        legacy = self._legacy(tmp_path, {"old": True})
        save_settings(tmp_path, "ns", {"new": True})
        assert load_settings(tmp_path, "ns") == {"new": True}
        assert legacy.is_file()

    def test_no_legacy_is_noop(self, tmp_path: Path):
        assert load_settings(tmp_path, "ns") == {}
        assert not (tmp_path / "plugins").exists()

    def test_idempotent(self, tmp_path: Path):
        self._legacy(tmp_path, {"a": 1})
        assert load_settings(tmp_path, "ns") == {"a": 1}
        assert load_settings(tmp_path, "ns") == {"a": 1}
        assert not (tmp_path / "plugins" / "ns.json").exists()

    def test_moved_file_is_cached_normally(self, tmp_path: Path, monkeypatch):
        """搬迁后走的还是新路径的 mtime 缓存（不为了搬迁破缓存）。"""
        import src.plugin.settings as mod

        self._legacy(tmp_path, {"a": 1})
        calls: list[str] = []
        orig = mod.read_text_smart
        monkeypatch.setattr(
            mod, "read_text_smart",
            lambda name, data: (calls.append(name), orig(name, data))[1])
        load_settings(tmp_path, "ns")
        load_settings(tmp_path, "ns")
        assert calls == ["config.json"]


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
