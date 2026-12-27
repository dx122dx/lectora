# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件脚本命令层：``scripts list / info / run`` 与 ``-cplugin`` 端到端。"""
from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, cast

import pytest

from tests.support import find_node, make_config, make_session_from
from lectora.components.cli.parser import build_parser
from lectora.cli._reserved import extract_reserved
from lectora.components.cli.commands.scripts import _script_argv
from lectora.components.config import AppConfig, ConfigError
from lectora.utils.identifier import Identifier
from lectora.components.module.policy import ParallelPolicy
from lectora.core.session import Session, session_scope
from lectora.components.module.module import ModuleManifest
from lectora.utils.permissions import resolve_placeholders
from lectora.components.plugin.script import (PluginScript, ScriptContext, ScriptManifest,
                               derive_script_token)
from lectora.components.plugin.settings import PluginSettingsStore
from lectora.facade import Facade
from lectora.components.security import TokenKind
from tests._paths import ROOT
from lectora.components.cli.component import CliComponent
from lectora.components.plugin.component import PluginRegistryComponent
from lectora.components.task.component import TaskComponent




# --------------------------------------------------------------------------- #
# 命令层：list / info / run（合成插件）
# --------------------------------------------------------------------------- #

_ECHO_CODE = '''\
from lectora.components.plugin.script import PluginScript, ScriptManifest


def run(ctx, argv):
    print("ARGV=" + "|".join(argv))
    print("PLUGIN=" + str(ctx.plugin))
    return 7


SCRIPT = PluginScript(
    manifest=ScriptManifest("echo", description="回显参数",
                            uri_permissions=("get://assets/**",)),
    run=run,
)
'''

_BOOM_CODE = '''\
from lectora.components.plugin.script import PluginScript, ScriptManifest


def run(ctx, argv):
    raise RuntimeError("炸了")


SCRIPT = PluginScript(manifest=ScriptManifest("boom"), run=run)
'''

_CONTRIB_CODE = '''\
from lectora.components.plugin.script import PluginScript, ScriptManifest


def run(ctx, argv):
    ctx.contribute("source", "book-1", {
        "description": "脚本加的书",
        "path": "T/book-1/",
        "pipeline": [{"module": "plug:noop", "params": {}}],
    })
    return 0


SCRIPT = PluginScript(manifest=ScriptManifest("add-book"), run=run)
'''


def _project(tmp_path: Path, scripts: dict, *,
             trusted: bool = True, perms: dict | None = None) -> AppConfig:
    """造一个带脚本声明的插件项目（插件目录 + 数据 / 内容 / 资源目录）。

    ``perms``：脚本名 → ``uri_permissions``（不给 = 不声明 —— 用于测「没声明权限
    就写不进去」）。
    """
    for d in ("data", "content", "assets", "tasks"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    plug = tmp_path / "plugins" / "plug"
    (plug / "scripts").mkdir(parents=True, exist_ok=True)
    for name, code in scripts.items():
        (plug / "scripts" / f"{name}.py").write_text(code, encoding="utf-8")
    decls: dict = {}
    for name in scripts:
        ref = f"scripts.{name}:SCRIPT"
        declared = (perms or {}).get(name)
        decls[name] = (ref if not declared
                       else {"ref": ref, "uri_permissions": declared})
    (plug / "plugin.json").write_text(json.dumps({
        "id": "plug", "version": "2.0.0", "api_version": 2,
        "provides": {"lectora:script": decls},
    }, ensure_ascii=False), encoding="utf-8")
    overrides = {"plugin.trusted": "true"} if trusted else {}
    return make_config(root=tmp_path, overrides=overrides)


def _load(config: AppConfig) -> AppConfig:
    """返回配置对象；插件注册表由 Session 按需加载（测试不预先装配）。"""
    return config


@contextlib.contextmanager
def _open(config: AppConfig, **fields):
    """新 Session + 作用域：命令跑在独立环境里，断言可在作用域内继续。"""
    args = argparse.Namespace(**fields)
    sess = make_session_from(config)
    with session_scope(sess, global_fallback=True):
        yield sess, args


def _run_code(config: AppConfig, action: str, **fields) -> int:
    """跑一次 scripts 子命令并取退出码（``reserved_tail`` 由 Cli 注入）。"""
    with _open(config, **fields) as (sess, args):
        with pytest.raises(SystemExit) as e:
            find_node(sess.get[CliComponent](), "scripts", action).run(args)
        return int(e.value.code or 0)


class TestCmdScriptsListInfo:
    def test_list(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "list") == 0
        out = capsys.readouterr().out
        assert "plug:echo" in out
        assert "回显参数" in out

    def test_list_without_scripts(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {}))
        assert _run_code(env, "list") == 0
        assert "没有插件提供脚本" in capsys.readouterr().out

    def test_list_shows_untrusted_reason(self, tmp_path, capsys):
        """未信任 → 列不出脚本，但要说明原因与下一步。"""
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE},
                                trusted=False))
        assert _run_code(env, "list") == 0
        captured = capsys.readouterr()
        assert "untrusted" in captured.err
        assert "plugins trust plug" in captured.err

    def test_list_when_plugins_disabled(self, tmp_path, capsys):
        config = make_config(root=tmp_path,
                           overrides={"plugin.enabled": "false"})
        assert _run_code(config, "list") == 0
        assert "插件未启用" in capsys.readouterr().err

    def test_info_all(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "info", names=[]) == 0
        out = capsys.readouterr().out
        assert "plug:echo" in out
        assert "get://assets/**" in out       # 所需权限
        assert "plugin:plug" in out           # 来源

    def test_info_by_name(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "info", names=["plug:echo"]) == 0
        assert "plug:echo" in capsys.readouterr().out

    def test_info_bare_name(self, tmp_path, capsys):
        """裸名走「内置优先 + 插件唯一匹配」。"""
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "info", names=["echo"]) == 0
        assert "plug:echo" in capsys.readouterr().out

    def test_info_missing_exits_1(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "info", names=["nosuch"]) == 4
        assert "未找到脚本" in capsys.readouterr().err


class TestCmdScriptsRun:
    def test_passthrough_and_exit_code(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        code = _run_code(env, "run", name="plug:echo",
                         argv=["--force", "--url", "X"], reserved_tail=None)
        assert code == 7                       # 退出码 = 脚本返回值
        out = capsys.readouterr().out
        assert "ARGV=--force|--url|X" in out
        assert "PLUGIN=plug" in out            # 上下文拿到了插件身份

    def test_run_creates_task(self, tmp_path):
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        with _open(config, name="plug:echo", argv=[],
                   reserved_tail=None) as (sess, args):
            with pytest.raises(SystemExit):
                find_node(sess.get[CliComponent](), "scripts", "run").run(args)
            task = sess.get[TaskComponent]().get("script", "plug:echo")
            assert task is not None
            assert task.snapshot.get("state") == "done"

    def test_reserved_params_pass_through_after_terminator(self, tmp_path,
                                                          capsys):
        """``--`` 之后连 ``-c`` 形态都原样给脚本（不被保留参数解析吃掉）。"""
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        reserved = extract_reserved(["run", "plug:echo", "--", "-cx=y"])
        args = argparse.Namespace(scripts_cmd="run", name="plug:echo")
        args.argv = ["--", "-cx=y"]
        args.reserved_tail = reserved.tail
        sess = make_session_from(config)
        with session_scope(sess, global_fallback=True):
            with pytest.raises(SystemExit) as e:
                find_node(sess.get[CliComponent](), "scripts", "run").run(args)
            assert int(e.value.code or 0) == 7
        assert "ARGV=-cx=y" in capsys.readouterr().out

    def test_no_args(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "run", name="plug:echo", argv=[],
                         reserved_tail=None) == 7
        assert "ARGV=" in capsys.readouterr().out

    def test_missing_script_exits_1(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "run", name="nosuch", argv=[],
                         reserved_tail=None) == 4
        assert "未找到脚本" in capsys.readouterr().err

    def test_script_crash_is_reported(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"boom": _BOOM_CODE}))
        assert _run_code(env, "run", name="plug:boom", argv=[],
                         reserved_tail=None) == 8
        assert "脚本执行失败" in capsys.readouterr().err

    def test_plugins_disabled_exits_1(self, tmp_path, capsys):
        config = make_config(root=tmp_path,
                           overrides={"plugin.enabled": "false"})
        assert _run_code(config, "run", name="plug:echo", argv=[],
                         reserved_tail=None) == 5
        assert "插件未启用" in capsys.readouterr().err

    def test_contribute_writes_overlay(self, tmp_path, capsys):
        """跑通整条链：脚本经 ctx.contribute → 贡献 URI → 下次加载看得到。

        前提是**声明了权限**（没声明就写不进去，见下一个用例）。
        """
        env = _load(_project(
            tmp_path, {"add-book": _CONTRIB_CODE},
            perms={"add-book": [
                "get://contribution/dynamic/new/source/plug/*"]}))
        assert _run_code(env, "run", name="plug:add-book", argv=[],
                         reserved_tail=None) == 0

        raw = json.loads(
            (tmp_path / "data" / "plugins" / "plug"
             / "contributions.json").read_text(encoding="utf-8"))
        assert raw["lectora:source"][0]["id"] == "plug:book-1"

        trusted = _load(make_config(root=tmp_path,
                                  overrides={"plugin.trusted": "true"}))
        with _open(trusted) as (sess, _args):
            from lectora.components.catalog.kinds import SOURCE_KIND
            from lectora.components.contribution.component import \
                ContributionsComponent

            reg = sess.get[PluginRegistryComponent]()
            assert reg is not None
            items = sess.get[ContributionsComponent]().list(SOURCE_KIND.id)
            names = [c.qualified_name for c in items]
            assert names == ["plug:book-1"]
            assert items[0].data.description == "脚本加的书"

    def test_contribute_needs_declared_permission(self, tmp_path, capsys):
        """没声明权限 → 脚本写不进去：CLI 退出码 1，且**不落盘**。"""
        env = _load(_project(tmp_path, {"add-book": _CONTRIB_CODE}))
        assert _run_code(env, "run", name="plug:add-book", argv=[],
                         reserved_tail=None) == 8
        assert not (tmp_path / "data" / "plugins" / "plug"
                    / "contributions.json").exists()
        assert "脚本执行失败" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# -cplugin:<ns>:<key>=<v>（真命令行端到端）
# --------------------------------------------------------------------------- #

_REPO = ROOT

_DUMP_CODE = '''\
from lectora.components.plugin.script import PluginScript, ScriptManifest


def run(ctx, argv):
    for k in sorted(ctx.settings):
        print(f"{k}={ctx.settings[k]}")
    return 0


SCRIPT = PluginScript(manifest=ScriptManifest("dump"), run=run)
'''


@pytest.mark.e2e
class TestCliOverrideEndToEnd:
    """``-cplugin:<ns>:<key>=<v>`` 一路到达脚本的 ``ctx.settings``。

    走子进程：引导在 ``lectora/cli/_main.py``，解析与派发在命令节点树。
    顺带钉住优先级（**CLI 覆盖 > 配置文件**）与「不落盘」。
    """

    @staticmethod
    def _run_cli(root: Path, *args: str):
        return subprocess.run(
            [sys.executable, str(_REPO / "main.py"), f"-Droot={root}", *args],
            capture_output=True, text=True, encoding="utf-8", timeout=180,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def test_override_beats_file_and_is_not_persisted(self, tmp_path):
        _project(tmp_path, {"dump": _DUMP_CODE})
        PluginSettingsStore(tmp_path / "data").save("plug", {"base_url": "file://"})

        r = self._run_cli(tmp_path, "-cplugin.trusted=true",
                          "-cplugin:plug:base_url=https://cli/",
                          "scripts", "run", "plug:dump")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "base_url=https://cli/" in r.stdout
        # 不落盘：文件里仍是原值
        assert PluginSettingsStore(tmp_path / "data").load("plug", with_overrides=False) == {"base_url": "file://"}

    def test_file_value_without_override(self, tmp_path):
        _project(tmp_path, {"dump": _DUMP_CODE})
        PluginSettingsStore(tmp_path / "data").save("plug", {"base_url": "file://"})
        r = self._run_cli(tmp_path, "-cplugin.trusted=true",
                          "scripts", "run", "plug:dump")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "base_url=file://" in r.stdout
