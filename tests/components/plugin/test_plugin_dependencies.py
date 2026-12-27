# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件间依赖：requires 解析、拓扑激活、失败传播、内置来源与冲突。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from lectora.components.config import ConfigError
from lectora.components.paths.layout import Paths
from lectora.components.plugin.loader import load_plugins
from lectora.components.plugin.manifest import parse_manifest
from lectora.components.plugin.root import PluginRoot
from lectora.components.plugin.view import PluginView


def _paths(root: Path) -> Paths:
    return Paths(
        project_root=root,
        data_dir=root / "data",
        content_dir=root / "content",
        assets_dir=root / "assets",
        tasks_dir=root / "tasks",
        overrides_dir=root / "overrides",
        plugin_code_dir=root / "plugins",
    )


def _write_plugin(directory: Path, manifest: dict, *,
                  log: Path | None = None, marker: str = "") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "plugin.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (directory / "entry").mkdir(exist_ok=True)
    (directory / "entry" / "__init__.py").write_text("", encoding="utf-8")
    append = (f"open({str(log)!r}, 'a', encoding='utf-8').write({marker!r} + '\\n')"
              if log is not None and marker else "pass")
    (directory / "entry" / "mod.py").write_text(
        "from lectora.components.module import Module, ModuleManifest\n"
        "from lectora.components.module.policy import ParallelPolicy\n"
        f"{append}\n"
        "MOD = Module(manifest=ModuleManifest(id='m', io={}, "
        "parallel=ParallelPolicy(mode='raw')), run=lambda b, c: None)\n",
        encoding="utf-8")
    return directory


def _plugin_manifest(pid: str, *, version: str = "1.0.0",
                     requires: dict | None = None, **extra) -> dict:
    data = {
        "id": pid, "version": version, "api_version": 2,
        "provides": {"lectora:pipeline.module": {"m": "entry.mod:MOD"}},
    }
    if requires is not None:
        data["requires"] = requires
    data.update(extra)
    return data


def _new_contributions():
    from lectora.components.contribution.builtins import register_builtin_kinds
    from lectora.components.contribution.registry import Contributions
    c = Contributions()
    register_builtin_kinds(c)
    return c


def _load(root: Path, *, builtin: Path | None = None, trusted: bool = True,
          contributions=None):
    view = PluginView(_paths(root), assume_trusted=trusted,
                      builtin_dir=builtin or root / "no-builtin")
    return load_plugins(view, contributions=contributions)


class TestManifestRequires:
    def test_requires_default_empty(self, tmp_path):
        folder = _write_plugin(tmp_path / "p", _plugin_manifest("p"))
        assert parse_manifest(PluginRoot("p", folder=folder)).requires == {}

    def test_requires_parsed(self, tmp_path):
        folder = _write_plugin(
            tmp_path / "p", _plugin_manifest("p", requires={"base": ">=1,<2",
                                                            "other": "*"}))
        assert parse_manifest(PluginRoot("p", folder=folder)).requires == {
            "base": ">=1,<2", "other": "*"}

    @pytest.mark.parametrize("value", [
        ["base"], {"bad/id": ">=1"}, {"": ">=1"}, {"base": "not-a-spec"}])
    def test_bad_requires_rejected(self, tmp_path, value):
        folder = _write_plugin(tmp_path / "p",
                               _plugin_manifest("p", requires=value))
        with pytest.raises(ConfigError):
            parse_manifest(PluginRoot("p", folder=folder))


class TestDependencyActivation:
    def test_missing_dependency_blocks(self, tmp_path):
        _write_plugin(tmp_path / "plugins" / "a",
                      _plugin_manifest("a", requires={"ghost": ">=1"}))
        reg = _load(tmp_path)
        assert "缺少依赖 ghost" in reg.status["a"]
        assert reg.manifests == {}

    def test_version_mismatch_blocks(self, tmp_path):
        _write_plugin(tmp_path / "plugins" / "b", _plugin_manifest("b", version="1.5.0"))
        _write_plugin(tmp_path / "plugins" / "a",
                      _plugin_manifest("a", requires={"b": ">=2"}))
        reg = _load(tmp_path)
        assert "不满足" in reg.status["a"]
        assert "b" in reg.manifests
        assert "a" not in reg.manifests

    def test_disabled_dependency_blocks_dependent(self, tmp_path):
        _write_plugin(tmp_path / "plugins" / "b",
                      _plugin_manifest("b", enabled=False))
        _write_plugin(tmp_path / "plugins" / "a", _plugin_manifest("a", requires={"b": ""}))
        reg = _load(tmp_path)
        assert reg.status["b"] == "disabled"
        assert "依赖 b 已禁用" in reg.status["a"]
        assert reg.manifests == {}

    def test_activation_follows_dependency_before_priority(self, tmp_path):
        log = tmp_path / "order.log"
        _write_plugin(tmp_path / "plugins" / "a",
                      _plugin_manifest("a", requires={"b": ">=1"}, priority=1),
                      log=log, marker="a")
        _write_plugin(tmp_path / "plugins" / "b",
                      _plugin_manifest("b", priority=100),
                      log=log, marker="b")
        reg = _load(tmp_path)
        assert reg.status == {"a": "ok", "b": "ok"}
        assert log.read_text(encoding="utf-8").splitlines() == ["b", "a"]

    def test_untrusted_dependency_blocks_dependent(self, tmp_path, monkeypatch):
        _write_plugin(tmp_path / "plugins" / "b", _plugin_manifest("b"))
        _write_plugin(tmp_path / "plugins" / "a", _plugin_manifest("a", requires={"b": ""}))
        monkeypatch.setattr("lectora.components.plugin.loader.ask_user",
                            lambda *a, **k: False)
        reg = _load(tmp_path, trusted=False)
        assert reg.status["b"] == "untrusted"
        assert "依赖 b 未加载" in reg.status["a"]
        assert "a" not in reg.manifests

    def test_cycle_blocks_all_members(self, tmp_path):
        _write_plugin(tmp_path / "plugins" / "a", _plugin_manifest("a", requires={"b": ""}))
        _write_plugin(tmp_path / "plugins" / "b", _plugin_manifest("b", requires={"a": ""}))
        reg = _load(tmp_path)
        assert "循环" in reg.status["a"]
        assert "循环" in reg.status["b"]
        assert reg.manifests == {}

    def test_dependent_of_cycle_also_blocked(self, tmp_path):
        _write_plugin(tmp_path / "plugins" / "a", _plugin_manifest("a", requires={"b": ""}))
        _write_plugin(tmp_path / "plugins" / "b", _plugin_manifest("b", requires={"a": ""}))
        _write_plugin(tmp_path / "plugins" / "c", _plugin_manifest("c", requires={"a": ""}))
        reg = _load(tmp_path)
        assert "循环" in reg.status["c"]
        assert "c" not in reg.manifests


class TestBuiltinAndConflicts:
    def test_builtin_is_trusted_and_wins_duplicate(self, tmp_path):
        builtin = tmp_path / "lectora"
        _write_plugin(builtin / "x", _plugin_manifest("x"))
        _write_plugin(tmp_path / "plugins" / "x", _plugin_manifest("x", version="9.0.0"))
        contribs = _new_contributions()
        reg = _load(tmp_path, builtin=builtin, trusted=False,
                    contributions=contribs)
        assert reg.status["x"] == "ok"
        assert reg.manifests["x"].version == "1.0.0"
        assert any("已被" in issue for issue in reg.issues)
        assert contribs.has("pipeline.module", "x:m")

    def test_user_duplicate_id_rejected(self, tmp_path):
        _write_plugin(tmp_path / "plugins" / "one", _plugin_manifest("dup"))
        _write_plugin(tmp_path / "plugins" / "two", _plugin_manifest("dup"))
        reg = _load(tmp_path)
        assert reg.status["dup"] == "ok"
        assert any("已被" in issue for issue in reg.issues)

    def test_diagnostics_report_requires_problems(self, tmp_path):
        _write_plugin(tmp_path / "plugins" / "a",
                      _plugin_manifest("a", requires={"ghost": "*"}))
        _write_plugin(tmp_path / "plugins" / "b",
                      _plugin_manifest("b", requires={"a": "*"}))
        view = PluginView(_paths(tmp_path),
                          builtin_dir=tmp_path / "no-builtin")
        by_id = {i.id: i for i in view.infos()}
        assert "缺少依赖 ghost" in by_id["a"].requires_missing
        assert "依赖 a 不可用" in by_id["b"].requires_missing
        _write_plugin(tmp_path / "plugins" / "c",
                      _plugin_manifest("c", requires={"d": "*"}))
        _write_plugin(tmp_path / "plugins" / "d",
                      _plugin_manifest("d", requires={"c": "*"}))
        view2 = PluginView(_paths(tmp_path),
                           builtin_dir=tmp_path / "no-builtin")
        cycles = {i.id: i for i in view2.infos()}
        assert any("循环" in m for m in cycles["c"].requires_missing)
        assert any("循环" in m for m in cycles["d"].requires_missing)

    def test_bad_overlay_leaves_no_registration(self, tmp_path):
        from lectora.components.plugin.overlay import overlay_path

        _write_plugin(tmp_path / "plugins" / "p", _plugin_manifest("p"))
        bad = overlay_path(tmp_path / "data", "p")
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text("[]", encoding="utf-8")
        contribs = _new_contributions()
        reg = _load(tmp_path, contributions=contribs)
        assert reg.status["p"].startswith("error")
        assert "p" not in reg.manifests
        assert "p" not in reg.roots
        assert not contribs.has("pipeline.module", "p:m")

    def test_find_and_roots_use_winning_duplicate(self, tmp_path):
        for folder, marker in (("one", "ONE"), ("two", "TWO")):
            base = tmp_path / "plugins" / folder
            manifest = _plugin_manifest("dup", provides={
                "lectora:pipeline.module": {"m": "entry.mod:MOD"},
            })
            _write_plugin(base, manifest, marker=marker)
        reg = _load(tmp_path)
        assert reg.status["dup"] == "ok"
        assert reg.view is not None
        infos, missing = reg.view.find(["dup"])
        assert not missing and len(infos) == 1
        assert infos[0].name == "one"
        assert reg.roots["dup"].folder == (tmp_path / "plugins" / "one")
