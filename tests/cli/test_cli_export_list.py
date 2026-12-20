# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``export --list``：列出可用格式（本地配置 + 插件贡献）。

关注点：帮助文本不再带格式清单；``--list`` 走 Session 的目录缓存；缺 ``-f``
时按用法错误退出（而不是 argparse 报错）。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from tests.support import find_node, make_config, make_session
from lectora.components.config import AppConfig
from lectora.core.session import Session, session_scope
from lectora.components.cli.component import CliComponent


def _write_formats(root: Path, items: list[dict]) -> None:
    data = root / "data"
    data.mkdir(exist_ok=True)
    (data / "exports.json").write_text(json.dumps(items, ensure_ascii=False),
                                       encoding="utf-8")


def _run(root: Path, **kw) -> None:
    base = dict(format=None, spec=[], list=False, output=None,
                name="", override=[])
    base.update(kw)
    args = argparse.Namespace(**base)
    sess = make_session(root)
    with session_scope(sess, global_fallback=True):
        find_node(sess.get[CliComponent](), "export").run(args)


def test_list_shows_configured_formats(tmp_path: Path, capsys):
    _write_formats(tmp_path, [
        {"id": "builtin:txt", "name": "纯文本", "description": "纯文本导出"},
        {"id": "builtin:docx"},
    ])

    _run(tmp_path, list=True)

    out = capsys.readouterr().out
    assert "builtin:txt" in out
    assert "builtin:docx" in out
    assert "纯文本" in out


def test_list_without_formats_says_so(tmp_path: Path, capsys):
    _run(tmp_path, list=True)
    assert "没有可用格式" in capsys.readouterr().out


def test_missing_format_is_usage_error(tmp_path: Path, capsys):
    _write_formats(tmp_path, [{"id": "builtin:txt"}])

    with pytest.raises(SystemExit) as e:
        _run(tmp_path)

    assert int(e.value.code or 0) == 2          # Exit.USAGE
    assert "export --list" in capsys.readouterr().err
