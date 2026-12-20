# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""CLI 冒烟测试：以子进程方式跑 ``main.py``，检查退出码与关键输出。

每个子进程显式走 ``coverage run --parallel-mode``，让 pytest-cov 在
session 末尾自动 combine 父子数据（需要 pyproject.toml 的
``[tool.coverage.run]`` 里 ``parallel = true`` + ``branch = true``）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import pytest

from tests._paths import ROOT
from tests.support import make_config

pytestmark = pytest.mark.e2e

_PY = sys.executable
_TIMEOUT = 60

_COV_ARGS = ["-m", "coverage", "run", "--parallel-mode",
             "--source=src,plugins"]


def _run(*args: str, timeout: int = _TIMEOUT) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"      # rich 输出含 ▸ 等非 GBK 字符
    return subprocess.run(
        [_PY, *_COV_ARGS, "main.py", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


# --------------------------------------------------------------------------- #
# help
# --------------------------------------------------------------------------- #

class TestHelp:
    def test_help(self):
        r = _run("--help")
        assert r.returncode == 0
        for kw in ("sources", "export", "browse", "plugins", "list", "read"):
            assert kw in r.stdout, f"{kw!r} 未出现在 --help"

    def test_no_args_exits_nonzero(self):
        r = _run()
        assert r.returncode != 0


class TestHelpRendering:
    """Rich 帮助渲染：非 TTY 下纯文本（无 ANSI）、内容与分组不丢。"""

    def test_help_is_plain_text(self):
        r = _run("--help")
        assert r.returncode == 0
        assert "\x1b" not in r.stdout            # 无 ANSI 转义
        assert "[bold" not in r.stdout           # markup 未被原样打印
        assert "用法: " in r.stdout
        assert "命令" in r.stdout

    def test_subcommand_help_shares_renderer(self):
        for args in (("plugins", "--help"), ("export", "--help"),
                     ("browse", "--help")):
            r = _run(*args)
            assert r.returncode == 0
            assert "\x1b" not in r.stdout
            assert "--help" in r.stdout

    def test_subcommand_list_keeps_help_text(self):
        """子命令列表要带说明：help 登记在 argparse 的伪 action 上。"""
        r = _run("--help")
        assert "启动本地 Web 阅读器" in r.stdout
        assert "列出目录树" in r.stdout

    def test_group_titles_localized(self):
        r = _run("plugins", "--help")
        assert "命令" in r.stdout                 # subparsers 组（子命令式）
        assert "选项" in r.stdout
        assert "positional arguments" not in r.stdout
        assert "optional arguments" not in r.stdout

    def test_help_config_table(self):
        """「配置覆盖」表由 RichTable 渲染：关键列与内容不丢、不粘连。"""
        r = _run("--help")
        assert r.returncode == 0
        for kw in ("KEY", "TYPE", "DEFAULT", "log.level",
                   "data/sources.json"):
            assert kw in r.stdout, f"{kw!r} 未出现在 --help"
        # 超长 key 不得与 TYPE 粘连（列宽表回归守卫）
        assert "server.auth.cookie-daysint" not in r.stdout


class TestParserClass:
    """结构不变量：子命令解析器由 add_subparsers 继承根 parser 的类。"""

    def test_subparsers_inherit_rich_parser(self):
        import argparse

        from lectora.components.cli.help import RichArgumentParser
        from lectora.components.cli.parser import build_parser

        subs = [a for a in build_parser()._actions
                if isinstance(a, argparse._SubParsersAction)]
        assert subs, "根 parser 未注册子命令"
        for name, sub in subs[0].choices.items():
            assert isinstance(sub, RichArgumentParser), name


class TestHelpRenderer:
    """直调用例：彩色分支与输出流在子进程里跑不到（stdout 永远是管道）。"""

    def test_color_on_tty_adds_ansi(self, monkeypatch):
        import io

        from lectora.components.cli import help as _help
        from lectora.components.cli.parser import build_parser

        monkeypatch.setattr(_help, "_use_color", lambda: True)
        buf = io.StringIO()
        build_parser().print_help(file=buf)
        out = buf.getvalue()
        assert "\x1b[" in out                       # 有配色
        for kw in ("browse", "export", "plugins", "命令"):
            assert kw in out                        # 内容一个不少

    def test_explicit_file_is_honoured(self, capsys):
        import io

        from lectora.components.cli.parser import build_parser

        buf = io.StringIO()
        build_parser().print_help(file=buf)
        assert "browse" in buf.getvalue()
        assert capsys.readouterr().out == ""         # 没有落到 stdout

    def test_subcommand_help_writes_to_given_file(self, capsys):
        import argparse
        import io

        from lectora.components.cli.parser import build_parser

        subs = [a for a in build_parser()._actions
                if isinstance(a, argparse._SubParsersAction)]
        buf = io.StringIO()
        subs[0].choices["plugins"].print_help(file=buf)
        assert "config" in buf.getvalue()            # 子命令出现在帮助里
        assert capsys.readouterr().out == ""

    def test_export_help_points_to_list(self, tmp_path):
        """帮助不再列格式：格式清单由 ``export --list`` 给出（含插件贡献）。"""
        import argparse
        import io

        from lectora.components.cli.parser import build_parser
        from lectora.components.config import AppConfig

        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "exports.json").write_text(
            '[{"id": "builtin:txt"}]', encoding="utf-8")

        subs = [a for a in build_parser(make_config(root=tmp_path))._actions
                if isinstance(a, argparse._SubParsersAction)]
        buf = io.StringIO()
        subs[0].choices["export"].print_help(file=buf)
        out = buf.getvalue()
        assert "export --list" in out
        assert "builtin:txt" not in out


# --------------------------------------------------------------------------- #
# list
# --------------------------------------------------------------------------- #

class TestList:
    def test_list_root(self):
        r = _run("list")
        assert r.returncode == 0
        assert r.stdout.strip() != ""

    def test_list_subdir(self):
        r = _run("list", "Halu")
        assert r.returncode == 0

    def test_list_missing_dir(self):
        # 不存在的目录 → 未找到（4），不崩
        r = _run("list", "no/such/path")
        assert r.returncode == 4


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #

class TestRead:
    def test_read_missing(self):
        r = _run("read", "no/such/chapter")
        assert r.returncode != 0

    def test_read_no_args(self):
        r = _run("read")
        assert r.returncode != 0


# --------------------------------------------------------------------------- #
# plugins
# --------------------------------------------------------------------------- #

class TestPlugins:
    def test_no_subcommand_exits_2(self):
        """子命令式：必须给子命令（不再是「裸跑 = list」）。"""
        r = _run("plugins")
        assert r.returncode == 2

    def test_plugins_check(self):
        r = _run("plugins", "check")
        # 0（全 OK）或 5（依赖缺失）
        assert r.returncode in (0, 5)

    def test_plugins_list(self):
        r = _run("plugins", "list")
        assert r.returncode == 0

    def test_plugins_info_by_name(self):
        r = _run("plugins", "info", "sudugu")
        assert r.returncode == 0
        assert "sudugu" in r.stdout

    def test_trust_requires_name(self):
        """写操作必须点名：不给名字不是"全部信任"的意思。"""
        r = _run("plugins", "trust")
        assert r.returncode == 2

    def test_trust_unknown_name_makes_no_write(self):
        r = _run("plugins", "trust", "no-such-plugin")
        assert r.returncode == 4
        assert "未找到插件" in r.stderr

    def test_list_rejects_name(self):
        r = _run("plugins", "list", "sudugu")
        assert r.returncode == 2

    def test_option_style_removed(self):
        """选项式（--list/--info/…）必须报错：只认子命令。"""
        r = _run("plugins", "--list")
        assert r.returncode == 2

    def test_config_lists_plugins(self):
        r = _run("plugins", "config")
        assert r.returncode == 0
        assert "插件配置" in r.stdout


# --------------------------------------------------------------------------- #
# 配置覆盖
# --------------------------------------------------------------------------- #

class TestConfigOverride:
    def test_log_level_override(self):
        r = _run("list", "-clog.level=WARNING")
        assert r.returncode == 0

    def test_unknown_key_exits_nonzero(self):
        r = _run("list", "-cno.such.key=1")
        assert r.returncode != 0

    def test_plugin_disable_via_config_key(self):
        r = _run("-cplugin.enabled=false", "list")
        assert r.returncode == 0

    def test_config_missing_file(self):
        r = _run("list", "-Dconfig.file=no-such.json")
        assert r.returncode != 0

    def test_config_and_usage_errors_are_both_printed(self):
        r = _run("-ca=0", "plugins", "sb")
        assert r.returncode == 2
        out = (r.stdout + r.stderr).replace("\n", "")
        assert "配置错误" in out and "取值非法" in out

    def test_config_error_alone_exits_3(self):
        r = _run("-ca=0", "read", "0")
        assert r.returncode == 3
        assert "配置错误" in r.stdout + r.stderr

    def test_help_still_works_with_bad_config(self):
        r = _run("-ca=0", "--help")
        assert r.returncode == 0
        assert "配置覆盖" in r.stdout
        assert "配置错误" in r.stdout + r.stderr


# --------------------------------------------------------------------------- #
# 引导键（-D）
# --------------------------------------------------------------------------- #

class TestBootKeys:
    """`-D` 引导键：`-c` 写引导键按未知配置键拒绝；`-D` 只收引导键。"""

    @pytest.mark.parametrize("arg", [
        "-croot=.", "-cdata=.", "-cconfig.file=x.json",
        "-cconfig.fail-fast=true",
    ])
    def test_c_rejects_boot_keys(self, arg):
        r = _run("list", "-cplugin.enabled=false", arg)
        assert r.returncode == 3, arg
        out = (r.stdout + r.stderr).replace("\n", "")
        assert "未知的 -c 键" in out

    def test_d_accepts_boot_key(self):
        r = _run("-Dconfig.fail-fast=false", "list", "-cplugin.enabled=false")
        assert r.returncode == 0
        assert "unrecognized" not in (r.stdout + r.stderr).lower()

    def test_d_rejects_other_keys(self):
        r = _run("-Dlog.level=DEBUG", "list", "-cplugin.enabled=false")
        assert r.returncode == 3
        # 引导键清单变长后 rich 会折行，匹配前先把换行去掉
        out = (r.stdout + r.stderr).replace("\n", "")
        assert "-D 只接受引导键" in out

    @pytest.mark.parametrize("arg, reason", [
        ("-Droot=", "路径不能为空"),
        ("-Ddata=", "路径不能为空"),
        ("-Dconfig.fail-fast=garbage", "需要布尔值"),
    ])
    def test_d_rejects_illegal_value(self, arg, reason):
        """引导键的值必须合法：不存在「静默当假的」输入。"""
        r = _run(arg, "list", "-cplugin.enabled=false")
        assert r.returncode == 3, arg
        out = (r.stdout + r.stderr).replace("\n", "")
        assert "启动参数错误" in out
        assert arg.split("=", 1)[0] in out
        assert reason in out


# --------------------------------------------------------------------------- #
# sources 子命令结构（对齐 plugins）
# --------------------------------------------------------------------------- #

class TestSourcesSubcommands:
    def test_no_subcommand_exits_2(self):
        """子命令式：必须给子命令（不再是「裸跑 = info」）。"""
        assert _run("sources").returncode == 2

    def test_option_style_removed(self):
        """选项式（--list/--info/--update）必须报错：只认子命令。"""
        assert _run("sources", "--update").returncode == 2

    def test_list_accepts_name(self):
        """list 与 info/update 共用 NAME 过滤：找不到 → 4（不再是用法错误）。"""
        assert _run("sources", "list", "no-such-source").returncode == 4

    def test_info_rejects_jobs(self):
        assert _run("sources", "info", "-j", "2").returncode == 2


# --------------------------------------------------------------------------- #
# override
# --------------------------------------------------------------------------- #

class TestOverride:
    def test_bad_syntax(self):
        # 没有 : 或 $ 分隔符 → argparse type 报错
        r = _run("sources", "update", "--override", "bad=value",
                 "-cplugin.enabled=false")
        assert r.returncode != 0

    def test_unknown_source(self):
        r = _run("sources", "update", "no-such-source",
                 "-cplugin.enabled=false")
        assert r.returncode != 0


# --------------------------------------------------------------------------- #
# 旧名 update（已改名 sources：只提示，不执行）
# --------------------------------------------------------------------------- #

class TestLegacyUpdateName:
    def test_bare_name_refused(self):
        r = _run("update")
        assert r.returncode == 2
        out = r.stdout + r.stderr
        assert "已改名" in out and "sources" in out
        assert "unrecognized arguments" not in out      # 别名吃掉了参数
        assert "正在更新" not in out                     # 没有真的去更新

    def test_trailing_args_absorbed(self):
        """带任意尾随参数也只给改名提示：不出现 argparse 的用法错误噪声。"""
        r = _run("update", "foo", "--override", "foo$bar=1", "-j", "4")
        assert r.returncode == 2
        out = r.stdout + r.stderr
        assert "已改名" in out
        assert "unrecognized arguments" not in out

    def test_old_name_help_redirects(self):
        """旧名不再提供帮助：直接给改名提示并退 2。"""
        r = _run("update", "--help")
        assert r.returncode == 2
        out = r.stdout + r.stderr
        assert "已改名" in out and "sources" in out


# --------------------------------------------------------------------------- #
# 子命令 --help
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# export --encoding（任意 codec，不是白名单）
# --------------------------------------------------------------------------- #

class TestExportEncoding:
    def test_unknown_codec_rejected(self):
        r = _run("export", "-f", "builtin:txt", "--encoding", "nope-8",
                 "-cplugin.enabled=false")
        assert r.returncode == 2                       # argparse 直接拒
        assert "未知编码" in r.stderr

    def test_any_codec_accepted(self):
        """不在旧白名单里的合法编码（如 gb18030）不再被 argparse 挡住。"""
        r = _run("export", "-f", "builtin:txt", "--encoding", "gb18030",
                 "-cplugin.enabled=false")
        assert r.returncode != 2
        assert "未知编码" not in r.stderr


# --------------------------------------------------------------------------- #
# 子命令 --help
# --------------------------------------------------------------------------- #

class TestSubcommandHelp:
    def test_sources_help(self):
        r = _run("sources", "--help")
        assert r.returncode == 0
        for kw in ("list", "info", "update"):
            assert kw in r.stdout, f"{kw!r} 未出现在 sources --help"

    def test_sources_update_help(self):
        r = _run("sources", "update", "--help")
        assert r.returncode == 0
        for kw in ("--override", "--jobs", "--tag", "--out-of-date",
                   "--force"):
            assert kw in r.stdout, f"{kw!r} 未出现在 sources update --help"

    def test_export_help(self):
        r = _run("export", "--help")
        assert r.returncode == 0
        assert "--format" in r.stdout
        assert "--override" in r.stdout

    def test_browse_help(self):
        r = _run("browse", "--help")
        assert r.returncode == 0
        assert "--port" in r.stdout

    def test_plugins_help(self):
        r = _run("plugins", "--help")
        assert r.returncode == 0
        for kw in ("list", "info", "check", "trust", "untrust", "config"):
            assert kw in r.stdout

    def test_read_help(self):
        r = _run("read", "--help")
        assert r.returncode == 0
        assert "--raw" in r.stdout

    def test_scripts_help(self):
        r = _run("scripts", "--help")
        assert r.returncode == 0
        for kw in ("list", "info", "run"):
            assert kw in r.stdout, f"{kw!r} 未出现在 scripts --help"


# --------------------------------------------------------------------------- #
# scripts（真插件：速读谷）
# --------------------------------------------------------------------------- #

_TRUST = "-cplugin.trusted=true"       # 跳过首次信任询问（免交互）


class TestScriptsCommand:
    """``scripts list / info / run`` 对仓内真插件的端到端行为。

    ``run`` 一律带 ``--dry-run``（不落盘）+ ``-cplugin:sudugu:title_fetch=false``
    （不联网，顺带把命令行覆盖打通到脚本）：这些用例不该写盘、不该发请求。
    """

    _OFFLINE = "-cplugin:sudugu:title_fetch=false"

    def test_list_shows_declared_scripts(self):
        r = _run(_TRUST, "scripts", "list")
        assert r.returncode == 0
        assert "sudugu:add-book" in r.stdout
        assert "sudugu:clear-cache" in r.stdout

    def test_info_shows_usage_and_permissions(self):
        """两个脚本各自的权限互相独立（加书不能删缓存，反之亦然）。"""
        r = _run(_TRUST, "scripts", "info", "sudugu:add-book")
        assert r.returncode == 0
        assert "get://contribution/dynamic/new/source/{ns}/*" in r.stdout

        r = _run(_TRUST, "scripts", "info", "sudugu:clear-cache")
        assert r.returncode == 0
        assert "delete://assets/modules/{ns}:get-txt/cache/**" in r.stdout

    def test_info_bare_name(self):
        r = _run(_TRUST, "scripts", "info", "add-book")
        assert r.returncode == 0
        assert "sudugu:add-book" in r.stdout

    def test_run_dry_run_positional(self):
        r = _run(_TRUST, self._OFFLINE, "scripts", "run",
                 "sudugu:add-book", "51", "--dry-run")
        assert r.returncode == 0, r.stdout + r.stderr
        assert '"book_id": "51"' in r.stdout
        assert "dry-run" in r.stdout

    def test_run_after_terminator_keeps_script_args(self):
        """``--`` 之后的参数原样给脚本（保留参数解析不再插手）。"""
        r = _run(_TRUST, self._OFFLINE, "scripts", "run",
                 "sudugu:add-book", "--", "51", "--dry-run")
        assert r.returncode == 0, r.stdout + r.stderr
        assert '"book_id": "51"' in r.stdout

    def test_run_rejects_old_flags(self):
        """``--book-id`` 这类 flag 不被接受：argparse 直接报错。"""
        r = _run(_TRUST, "scripts", "run", "sudugu:add-book",
                 "--book-id", "51")
        assert r.returncode != 0
        assert "--book-id" in r.stdout + r.stderr

    def test_run_unknown_script(self):
        r = _run(_TRUST, "scripts", "run", "no-such-script")
        assert r.returncode == 4
        assert "未找到脚本" in r.stdout + r.stderr

    def test_plugins_info_lists_scripts(self):
        """``plugins info`` 增列脚本声明（plugins 仍不加载插件代码）。"""
        r = _run("plugins", "info", "sudugu")
        assert r.returncode == 0
        assert "声明脚本" in r.stdout
        assert "add-book" in r.stdout and "clear-cache" in r.stdout