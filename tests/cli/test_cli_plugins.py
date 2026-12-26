# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``plugins`` 子命令：只读诊断 + 信任管理 + 配置（直调命令节点，不跑子进程）。

形态是子命令式（``plugins list / info / check / trust / untrust / config``）；
argparse 层的约束（无子命令 = 退出 2、``list`` 不接受 NAME、``trust`` 必须
点名）在 ``test_cli_smoke.py`` 里以子进程验证。

关注点：信任表写盘用的是 loader 的查找键、不可解析的插件不写记录、
诊断动作的退出码、config 的 dot 键读写与 user_params 提示。
"""
from __future__ import annotations


import argparse
import json
from pathlib import Path

import pytest

from tests.support import make_config
from tests.support import make_session_from
from tests.support import find_node
from lectora.components.config import AppConfig
from lectora.components.plugin.settings import PluginSettingsStore
from lectora.components.plugin.trust import load_trusted
from lectora.components.plugin.view import PluginView
from lectora.core.session import Session, session_scope
from lectora.components.cli.component import CliComponent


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


def _make_plugin(project: Path, folder: str,
                 extra: dict | None = None) -> Path:
    """造一个可解析的最小插件（``plugin.json`` 是判定的唯一必需文件）。"""
    box = project / "plugins" / folder
    manifest = {
        # id = 命名空间 / 唯一身份；目录名只是文件夹名（loader 不再要求相等）
        "id": folder, "version": "0.1.0", "api_version": 2,
    }
    manifest.update(extra or {})
    _write(box / "plugin.json", json.dumps(manifest))
    return box


def _make_broken(project: Path, folder: str) -> None:
    _write(project / "plugins" / folder / "plugin.json", "{ 不是 JSON")


def _run(config: AppConfig, cmd: str, *, names=(), **extra) -> None:
    """每次调用一个**新** Session：plugins 命令只用配置，不加载插件。"""
    fields = {"names": list(names)}
    fields.update(extra)
    args = argparse.Namespace(**fields)
    sess = make_session_from(config)
    path = ["plugins", cmd]
    if cmd == "config":
        path.append(str(extra.get("config_cmd") or "list"))
    with session_scope(sess, global_fallback=True):
        find_node(sess.get[CliComponent](), *path).run(args)      # 纯诊断，不需要身份


def _run_code(config: AppConfig, cmd: str, *, names=(), **extra) -> int:
    """跑一次并取退出码（正常返回按 0；trust / untrust / check 显式退出）。"""
    try:
        _run(config, cmd, names=names, **extra)
    except SystemExit as e:
        return int(e.code or 0)
    return 0


def _view(config: AppConfig) -> PluginView:
    return PluginView.from_boot(getattr(config, "boot"), config)


def _table(config: AppConfig) -> dict:
    return load_trusted(_view(config).trust_path)


def _info(config: AppConfig, name: str):
    """按 **id** 取发现结果（身份是 id，不是目录名）。"""
    return next(i for i in _view(config).infos() if i.id == name)


class TestHandleIsIdOnly:
    """``plugins NAME`` 只按 **id** 解析：目录名是文件夹名，与身份无关。

    让目录名也能当 handle，等于承认同一插件有两个"名字" —— 身份就不唯一了
    （信任表键、数据目录、token 前缀全都以 id 为准）。
    """

    def test_folder_name_is_not_a_handle(self, project, capsys):
        _make_plugin(project, "folder-x", {"id": "plug"})
        assert _run_code(make_config(root=project), "info",
                         names=["folder-x"]) == 4
        assert "未找到插件" in capsys.readouterr().err

    def test_id_is_the_handle(self, project, capsys):
        """按 id 能找到（``info`` 是只读动作，直接 return 0、不 sys.exit）。"""
        _make_plugin(project, "folder-x", {"id": "plug"})
        _run(make_config(root=project), "info", names=["plug"])
        assert "plug" in capsys.readouterr().out

    def test_trust_key_is_id_not_folder(self, project):
        _make_plugin(project, "folder-x", {"id": "plug"})
        config = make_config(root=project)
        assert _run_code(config, "trust", names=["plug"]) == 0
        assert set(_table(config)) == {"plug"}

    def test_untrust_by_id(self, project):
        _make_plugin(project, "folder-x", {"id": "plug"})
        config = make_config(root=project)
        assert _run_code(config, "trust", names=["plug"]) == 0
        assert _run_code(config, "untrust", names=["plug"]) == 0
        assert _table(config) == {}

    def test_config_is_keyed_by_id(self, project):
        """``plugins config`` 写 ``data/plugins/<id>/config.json``，与目录名无关。"""
        _make_plugin(project, "folder-x", {"id": "plug"})
        config = make_config(root=project)
        assert _run_code(config, "config", names=["plug"], config_cmd="set",
                         ns="plug", item="base_url=https://x/") == 0
        assert PluginSettingsStore((project / "data")).load("plug")["base_url"] == \
            "https://x/"
        assert not ((project / "data") / "plugins" / "folder-x").exists()

    def test_config_rejects_folder_name(self, project, capsys):
        _make_plugin(project, "folder-x", {"id": "plug"})
        assert _run_code(make_config(root=project), "config", config_cmd="get",
                         ns="folder-x", key="x") == 4
        assert "未找到插件" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# trust / untrust
# --------------------------------------------------------------------------- #

class TestTrust:
    def test_writes_loader_key_and_hash(self, project):
        """键与 hash 都要与 loader 的判定口径一致，否则"信任了也白信任"。"""
        _make_plugin(project, "plug")
        config = make_config(root=project)
        assert _run_code(config, "trust", names=["plug"]) == 0

        table = _table(config)
        assert list(table) == ["plug"]
        assert table["plug"]["version"] == "0.1.0"
        assert table["plug"]["hash"] == _info(config, "plug").digest

    def test_reread_by_loader(self, project):
        _make_plugin(project, "plug")
        config = make_config(root=project)
        assert _info(config, "plug").trusted is False

        assert _run_code(config, "trust", names=["plug"]) == 0
        assert _info(config, "plug").trusted is True

    def test_skips_unparseable(self, project):
        _make_broken(project, "broken")
        assert _run_code(make_config(root=project), "trust",
                         names=["broken"]) == 5    # 全部不可用 → 依赖错误
        assert _table(make_config(root=project)) == {}

    def test_unknown_name(self, project):
        _make_plugin(project, "plug")
        assert _run_code(make_config(root=project), "trust", names=["nope"]) == 4


class TestUntrust:
    def test_removes_entry(self, project):
        _make_plugin(project, "plug")
        config = make_config(root=project)
        assert _run_code(config, "trust", names=["plug"]) == 0
        assert _info(config, "plug").trusted is True

        assert _run_code(config, "untrust", names=["plug"]) == 0
        assert _table(config) == {}
        assert _info(config, "plug").trusted is False

    def test_missing_entry_is_noop(self, project, capsys):
        _make_plugin(project, "plug")
        assert _run_code(make_config(root=project), "untrust",
                         names=["plug"]) == 0
        assert "本就不在信任表中" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# list / info / check
# --------------------------------------------------------------------------- #

class TestDiagnostics:
    def test_list_shows_plugins(self, project, capsys):
        _make_plugin(project, "plug")
        _run(make_config(root=project), "list")
        out = capsys.readouterr().out
        assert "插件目录" in out and "plug" in out
        assert "ID" in out and "状态" in out       # 紧凑表，不再逐条详情

    def test_info_without_names_is_all(self, project, capsys):
        _make_plugin(project, "a")
        _make_plugin(project, "b")
        _run(make_config(root=project), "info")
        out = capsys.readouterr().out
        assert "a" in out and "b" in out and "目录" in out

    def test_info_shows_state(self, project, capsys):
        _make_plugin(project, "plug")
        _run(make_config(root=project), "info", names=["plug"])
        out = capsys.readouterr().out
        assert "plug" in out and "状态" in out

    def test_check_ok_and_bad(self, project):
        _make_plugin(project, "plug")
        config = make_config(root=project)
        assert _run_code(config, "check") == 0

        _make_broken(project, "broken")
        assert _run_code(config, "check") == 5

    def test_empty_dir(self, project, capsys):
        _run(make_config(root=project), "list")
        out = capsys.readouterr().out
        assert "lectora.webview" in out
        assert "内置" in out


# --------------------------------------------------------------------------- #
# 一次多个目标
# --------------------------------------------------------------------------- #

class TestMultipleTargets:
    def test_trust_two_plugins(self, project):
        _make_plugin(project, "a")
        _make_plugin(project, "b")
        config = make_config(root=project)
        assert _run_code(config, "trust", names=["a", "b"]) == 0
        assert sorted(_table(config)) == ["a", "b"]
        assert _info(config, "a").trusted and _info(config, "b").trusted

    def test_untrust_two_plugins(self, project):
        _make_plugin(project, "a")
        _make_plugin(project, "b")
        config = make_config(root=project)
        _run_code(config, "trust", names=["a", "b"])
        assert _run_code(config, "untrust", names=["a", "b"]) == 0
        assert _table(config) == {}

    def test_info_two_plugins(self, project, capsys):
        _make_plugin(project, "a")
        _make_plugin(project, "b")
        _run(make_config(root=project), "info", names=["a", "b"])
        out = capsys.readouterr().out
        assert "▸ a" in out and "▸ b" in out

    def test_check_with_names_ignores_others(self, project):
        """``check NAME`` 只看点名的：没点名的坏插件不影响退出码。"""
        _make_plugin(project, "good")
        _make_broken(project, "bad")
        config = make_config(root=project)
        assert _run_code(config, "check", names=["good"]) == 0
        assert _run_code(config, "check") == 5


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #

class TestConfig:
    def test_list_marks_uncreated(self, project, capsys):
        _make_plugin(project, "plug")
        assert _run_code(make_config(root=project), "config") == 0
        out = capsys.readouterr().out
        assert "插件配置" in out and "未创建" in out

    def test_set_then_get_roundtrip(self, project, capsys):
        _make_plugin(project, "plug")
        config = make_config(root=project)

        assert _run_code(config, "config", config_cmd="set", ns="plug",
                         item="base_url=https://x/") == 0
        assert PluginSettingsStore((project / "data")).load("plug") \
            == {"base_url": "https://x/"}
        capsys.readouterr()

        assert _run_code(config, "config", config_cmd="get", ns="plug",
                         key="base_url") == 0
        assert "https://x/" in capsys.readouterr().out

    def test_set_scalar_and_nesting(self, project):
        _make_plugin(project, "plug")
        config = make_config(root=project)
        _run_code(config, "config", config_cmd="set", ns="plug",
                  item="retry.max_times=3")
        _run_code(config, "config", config_cmd="set", ns="plug",
                  item="enabled=true")
        assert PluginSettingsStore((project / "data")).load("plug") \
            == {"retry": {"max_times": 3}, "enabled": True}

    def test_get_whole_config(self, project, capsys):
        _make_plugin(project, "plug")
        config = make_config(root=project)
        _run_code(config, "config", config_cmd="set", ns="plug", item="a=1")
        capsys.readouterr()
        assert _run_code(config, "config", config_cmd="get", ns="plug") == 0
        assert '"a": 1' in capsys.readouterr().out

    def test_get_missing_key_exits_1(self, project):
        _make_plugin(project, "plug")
        assert _run_code(make_config(root=project), "config",
                         config_cmd="get", ns="plug", key="nope") == 4

    def test_unset(self, project):
        _make_plugin(project, "plug")
        config = make_config(root=project)
        _run_code(config, "config", config_cmd="set", ns="plug",
                  item="retry.max_times=3")
        assert _run_code(config, "config", config_cmd="unset", ns="plug",
                         key="retry.max_times") == 0
        assert PluginSettingsStore((project / "data")).load("plug") == {"retry": {}}

    def test_unset_missing_is_noop(self, project, capsys):
        _make_plugin(project, "plug")
        assert _run_code(make_config(root=project), "config",
                         config_cmd="unset", ns="plug", key="nope") == 0
        assert "未设置" in capsys.readouterr().out

    def test_unknown_plugin_exits_1(self, project):
        _make_plugin(project, "plug")
        assert _run_code(make_config(root=project), "config",
                         config_cmd="get", ns="nope") == 4

    def test_set_needs_key_value(self, project, capsys):
        _make_plugin(project, "plug")
        assert _run_code(make_config(root=project), "config",
                         config_cmd="set", ns="plug", item="no-equals") == 2

    def test_set_hints_user_params(self, project, capsys):
        """插件声明过 user_params：键不在其中只提示、不阻塞（仍写入）。"""
        _make_plugin(project, "plug", extra={"user_params": ["base_url"]})
        config = make_config(root=project)
        assert _run_code(config, "config", config_cmd="set", ns="plug",
                         item="other=1") == 0
        assert "不在插件声明的可配置项中" in capsys.readouterr().out
        assert PluginSettingsStore((project / "data")).load("plug") == {"other": 1}

    def test_set_declared_key_has_no_hint(self, project, capsys):
        _make_plugin(project, "plug", extra={"user_params": ["base_url"]})
        config = make_config(root=project)
        _run_code(config, "config", config_cmd="set", ns="plug",
                  item="base_url=https://x/")
        assert "不在插件声明的可配置项中" not in capsys.readouterr().out
