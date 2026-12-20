# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""帮助目录 / help 主题 / 分页判定（非 TTY 不分页）。"""
from __future__ import annotations

import io
import re

import pytest

from lectora.cli._main import main
from lectora.components.cli.pager import needs_page, page_text
from lectora.components.cli.parser import build_parser


def _plain(help_text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", help_text)


def test_root_help_has_toc_and_help_topics():
    parser = build_parser()
    buf = io.StringIO()
    parser.print_help(buf)
    text = _plain(buf.getvalue())
    assert "目录" in text
    assert "main.py help config" in text
    assert "退出码" in text


def test_help_section_and_command(capsys):
    parser = build_parser()
    sub = next(a for a in parser._actions
               if isinstance(getattr(a, "choices", None), dict))
    buf = io.StringIO()
    sub.choices["export"].print_help(buf)  # type: ignore[index]
    text = _plain(buf.getvalue())
    assert "导出格式" in text and "覆盖规则" in text
    assert "-f" in text and "必填" in text
    assert "全局选项" in text and "-cKEY=VALUE" in text
    assert "相关退出码" in text and "8 任务失败" in text


def test_non_tty_never_pages():
    assert not needs_page("a\nb")
    assert page_text("a\nb") is False


def test_every_command_is_registered_node():
    """argparse 的子命令集合必须与根节点注册的子节点一致。"""
    from lectora.components.cli import Cli

    parser = build_parser()
    sub = next(a for a in parser._actions
               if isinstance(getattr(a, "choices", None), dict))
    assert sub.choices is not None
    assert set(sub.choices) == {node.name for node in Cli().children}


def test_help_topic_dispatch(capsys):
    main(["help", "config"])
    out = _plain(capsys.readouterr().out)
    assert "KEY" in out and "配置覆盖" in out


def test_help_unknown_topic_exits_2(capsys):
    with pytest.raises(SystemExit) as e:
        main(["help", "no-such-topic"])
    assert e.value.code == 2
    assert "未知帮助主题" in capsys.readouterr().err


def test_help_topic_warns_about_bad_config(capsys):
    main(["-ca=0", "help", "config"])
    out = _plain(capsys.readouterr().out)
    assert "KEY" in out
    assert "配置错误" in out
