# -*- coding: utf-8 -*-
"""``plugins`` 子命令：只读诊断 + 信任管理（直调 cmd_plugins，不跑子进程）。

关注点：信任表写盘用的是 loader 的查找键、不可解析的插件不写记录、
写操作必须点名、诊断动作的退出码。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from src.cli.commands.plugins import cmd_plugins
from src.core.config import AppConfig
from src.plugin.loader import _trusted_path, discover_plugins
from src.plugin.trust import load_trusted


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #

@pytest.fixture
def project(tmp_path: Path) -> Path:
    """最小项目根：data + plugins（与 AppConfig 的默认布局一致）。"""
    (tmp_path / "data").mkdir()
    (tmp_path / "plugins").mkdir()
    return tmp_path


def _write(rel: Path, text: str) -> None:
    rel.parent.mkdir(parents=True, exist_ok=True)
    rel.write_text(text, encoding="utf-8")


def _make_plugin(project: Path, folder: str) -> Path:
    """造一个可解析的最小插件（``plugin.json`` 是判定的唯一必需文件）。"""
    box = project / "plugins" / folder
    _write(box / "plugin.json", json.dumps({
        # name 必须与目录名一致（loader 会校验）
        "name": folder, "version": "0.1.0", "api_version": 1,
    }))
    return box


def _make_broken(project: Path, folder: str) -> None:
    _write(project / "plugins" / folder / "plugin.json", "{ 不是 JSON")


def _run(config: AppConfig, *, names=(), action="auto", check=False):
    args = argparse.Namespace(names=list(names), action=action, check=check)
    cmd_plugins(args, config)


def _run_code(config: AppConfig, *, names=(), action="auto",
              check=False) -> int:
    """跑一次并取退出码（trust / untrust / check 是终态动作，用退出码表达结果）。"""
    with pytest.raises(SystemExit) as e:
        _run(config, names=names, action=action, check=check)
    return int(e.value.code or 0)


def _table(config: AppConfig) -> dict:
    return load_trusted(_trusted_path(config))


def _info(config: AppConfig, name: str):
    return next(i for i in discover_plugins(config) if i.name == name)


# --------------------------------------------------------------------------- #
# --trust
# --------------------------------------------------------------------------- #

class TestTrust:
    def test_writes_loader_key_and_hash(self, project):
        """键与 hash 都要与 loader 的判定口径一致，否则"信任了也白信任"。"""
        _make_plugin(project, "plug")
        config = AppConfig(root=project)
        assert _run_code(config, names=["plug"], action="trust") == 0

        table = _table(config)
        assert list(table) == ["plug"]
        assert table["plug"]["version"] == "0.1.0"
        assert table["plug"]["hash"] == _info(config, "plug").digest

    def test_reread_by_loader(self, project):
        _make_plugin(project, "plug")
        config = AppConfig(root=project)
        assert _info(config, "plug").trusted is False

        assert _run_code(config, names=["plug"], action="trust") == 0
        assert _info(config, "plug").trusted is True

    def test_skips_unparseable(self, project):
        _make_broken(project, "broken")
        assert _run_code(AppConfig(root=project), names=["broken"],
                         action="trust") == 1     # 有跳过 → 退出码 1
        assert _table(AppConfig(root=project)) == {}

    def test_requires_name(self, project):
        _make_plugin(project, "plug")
        assert _run_code(AppConfig(root=project), action="trust") == 2

    def test_unknown_name(self, project):
        _make_plugin(project, "plug")
        assert _run_code(AppConfig(root=project), names=["nope"],
                         action="trust") == 1


# --------------------------------------------------------------------------- #
# --untrust
# --------------------------------------------------------------------------- #

class TestUntrust:
    def test_removes_entry(self, project):
        _make_plugin(project, "plug")
        config = AppConfig(root=project)
        assert _run_code(config, names=["plug"], action="trust") == 0
        assert _info(config, "plug").trusted is True

        assert _run_code(config, names=["plug"], action="untrust") == 0
        assert _table(config) == {}
        assert _info(config, "plug").trusted is False

    def test_missing_entry_is_noop(self, project, capsys):
        _make_plugin(project, "plug")
        assert _run_code(AppConfig(root=project), names=["plug"],
                         action="untrust") == 0
        assert "本就不在信任表中" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# list / info / check
# --------------------------------------------------------------------------- #

class TestDiagnostics:
    def test_default_lists_plugins(self, project, capsys):
        _make_plugin(project, "plug")
        _run(AppConfig(root=project))
        out = capsys.readouterr().out
        assert "插件目录" in out and "plug" in out

    def test_name_means_info(self, project, capsys):
        _make_plugin(project, "plug")
        _run(AppConfig(root=project), names=["plug"])
        out = capsys.readouterr().out
        assert "plug" in out and "状态" in out

    def test_list_rejects_names(self, project):
        _make_plugin(project, "plug")
        assert _run_code(AppConfig(root=project), names=["plug"],
                         action="list") == 2

    def test_check_ok_and_bad(self, project):
        _make_plugin(project, "plug")
        config = AppConfig(root=project)
        assert _run_code(config, check=True) == 0

        _make_broken(project, "broken")
        assert _run_code(config, check=True) == 1

    def test_empty_dir(self, project, capsys):
        _run(AppConfig(root=project))
        assert "（空）" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# 一次多个目标
# --------------------------------------------------------------------------- #

class TestMultipleTargets:
    def test_trust_two_plugins(self, project):
        _make_plugin(project, "a")
        _make_plugin(project, "b")
        config = AppConfig(root=project)
        assert _run_code(config, names=["a", "b"], action="trust") == 0
        assert sorted(_table(config)) == ["a", "b"]
        assert _info(config, "a").trusted and _info(config, "b").trusted

    def test_untrust_two_plugins(self, project):
        _make_plugin(project, "a")
        _make_plugin(project, "b")
        config = AppConfig(root=project)
        _run_code(config, names=["a", "b"], action="trust")
        assert _run_code(config, names=["a", "b"], action="untrust") == 0
        assert _table(config) == {}

    def test_info_two_plugins(self, project, capsys):
        _make_plugin(project, "a")
        _make_plugin(project, "b")
        _run(AppConfig(root=project), names=["a", "b"])
        out = capsys.readouterr().out
        assert "▸ a" in out and "▸ b" in out

    def test_check_with_names_ignores_others(self, project):
        """``--check NAME`` 只看点名的：没点名的坏插件不影响退出码。"""
        _make_plugin(project, "good")
        _make_broken(project, "bad")
        config = AppConfig(root=project)
        assert _run_code(config, names=["good"], check=True) == 0
        assert _run_code(config, check=True) == 1
