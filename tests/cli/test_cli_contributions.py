# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""contributions CLI：dynamic list/info/remove/path，不加载插件代码。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from tests.support import find_node, make_config, make_session
from lectora.components.config import AppConfig
from lectora.core.session import Session, session_scope
from lectora.components.cli.component import CliComponent


def _write(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "plugins" / "plug" / "contributions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "lectora:source": [{
            "id": "plug:book",
            "description": "测试书",
            "path": "T/book/",
            "pipeline": [{"module": "lectora:get-repo", "params": {}}],
        }]
    }, ensure_ascii=False), encoding="utf-8")
    return path


def _run(tmp_path, action: str, **kw):
    sess = make_session(tmp_path)
    args = argparse.Namespace(**kw)
    with session_scope(sess, global_fallback=True):
        find_node(sess.get[CliComponent](), "contributions", action).run(args)


def test_list_info_remove_path(tmp_path, capsys):
    path = _write(tmp_path)
    _run(tmp_path, "list", layer="dynamic", kind="", ns="")
    out = capsys.readouterr().out
    assert "plug:book" in out and "测试书" in out

    _run(tmp_path, "info", kind="source",
         ident="plug:book", layer="dynamic", ns="")
    out = capsys.readouterr().out
    assert "plug:book" in out and "测试书" in out

    _run(tmp_path, "path", ns="plug")
    assert str(path) in capsys.readouterr().out

    _run(tmp_path, "remove", kind="source", ident="plug:book")
    capsys.readouterr()
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert not raw.get("lectora:source")


def test_remove_missing_exits_4(tmp_path):
    _write(tmp_path)
    with pytest.raises(SystemExit) as e:
        _run(tmp_path, "remove", kind="source", ident="plug:nope")
    assert e.value.code == 4


def test_remove_requires_qualified_ident(tmp_path):
    _write(tmp_path)
    with pytest.raises(SystemExit) as e:
        _run(tmp_path, "remove", kind="source", ident="book")
    assert e.value.code == 2
