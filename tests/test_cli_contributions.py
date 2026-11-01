# -*- coding: utf-8 -*-
"""contributions CLI：dynamic list/info/remove/path，不加载插件代码。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from src.cli._main import startup_tokens
from src.cli.commands.contributions import cmd_contributions
from src.core.config import AppConfig
from src.core.session import Session, session_scope


def _write(tmp_path: Path) -> Path:
    path = tmp_path / "data" / "plugins" / "plug" / "contributions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "sources": [{
            "id": "plug:book",
            "description": "测试书",
            "path": "T/book/",
            "pipeline": [{"module": "builtin:get-repo", "params": {}}],
        }]
    }, ensure_ascii=False), encoding="utf-8")
    return path


def _run(tmp_path, **kw):
    config = AppConfig(root=tmp_path)
    sess = Session(config, argparse.Namespace(**kw),
                   load_plugins=False, configure_logging=False)
    with session_scope(sess, global_fallback=True):
        token, _app, _placeholder = startup_tokens(sess)
        cmd_contributions(sess, token)


def test_list_info_remove_path(tmp_path, capsys):
    path = _write(tmp_path)
    _run(tmp_path, contributions_cmd="list", layer="dynamic", kind="",
         ns="")
    out = capsys.readouterr().out
    assert "plug:book" in out and "测试书" in out

    _run(tmp_path, contributions_cmd="info", kind="source",
         ident="plug:book", layer="dynamic", ns="")
    out = capsys.readouterr().out
    assert "plug:book" in out and "测试书" in out

    _run(tmp_path, contributions_cmd="path", ns="plug")
    assert str(path) in capsys.readouterr().out

    _run(tmp_path, contributions_cmd="remove", kind="source",
         ident="plug:book")
    capsys.readouterr()
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert not raw.get("sources")


def test_remove_missing_exits_4(tmp_path):
    _write(tmp_path)
    with pytest.raises(SystemExit) as e:
        _run(tmp_path, contributions_cmd="remove", kind="source",
             ident="plug:nope")
    assert e.value.code == 4


def test_remove_requires_qualified_ident(tmp_path):
    _write(tmp_path)
    with pytest.raises(SystemExit) as e:
        _run(tmp_path, contributions_cmd="remove", kind="source",
             ident="book")
    assert e.value.code == 2
