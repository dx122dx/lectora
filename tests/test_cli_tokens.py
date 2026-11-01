# -*- coding: utf-8 -*-
"""tokens CLI：issue/list/info/revoke/prune（URI + 入口授予的管理身份）。"""
from __future__ import annotations

import argparse
import json

import pytest

from src.cli._main import startup_tokens
from src.cli.commands.tokens import cmd_tokens
from src.core.config import AppConfig
from src.core.session import Session, session_scope


def _run(tmp_path, **kw):
    config = AppConfig(root=tmp_path)
    sess = Session(config, argparse.Namespace(**kw),
                   load_plugins=False, configure_logging=False)
    with session_scope(sess, global_fallback=True):
        cli_token, _app, _placeholder = startup_tokens(sess)
        cmd_tokens(sess, cli_token)


def _issue(tmp_path, capsys, print_to="console"):
    _run(tmp_path, tokens_cmd="issue", kind="persistent", prefix="test",
         permissions="get://assets/**", ttl=None, note="unit",
         print_to=print_to)
    return capsys.readouterr().out.strip().splitlines()[-1]


def _digest(tmp_path) -> str:
    raw = json.loads((tmp_path / "data" / "lock" / "tokens.json")
                     .read_text(encoding="utf-8"))
    return raw[0]["digest"]


def test_issue_list_info_revoke(tmp_path, capsys):
    token = _issue(tmp_path, capsys, print_to="console")
    assert token.startswith("persistent:test/")

    _run(tmp_path, tokens_cmd="list", prefix="", kind="", long=False)
    out = capsys.readouterr().out
    assert "test" in out and "persistent" in out

    _run(tmp_path, tokens_cmd="info", prefix="test",
         digest=_digest(tmp_path)[:12])
    out = capsys.readouterr().out
    assert "digest" in out and "get://assets/**" in out

    _run(tmp_path, tokens_cmd="revoke", prefix="test",
         digest=_digest(tmp_path)[:12])
    capsys.readouterr()
    _run(tmp_path, tokens_cmd="list", prefix="", kind="", long=False)
    assert "没有 token" in capsys.readouterr().out


def test_issue_to_file_refuses_overwrite(tmp_path, capsys):
    path = tmp_path / "token.txt"
    _issue(tmp_path, capsys, print_to=str(path))
    assert path.is_file()
    with pytest.raises(SystemExit) as e:
        _issue(tmp_path, capsys, print_to=str(path))
    assert e.value.code == 2


def test_internal_tokens_are_hidden_and_protected(tmp_path, capsys):
    _run(tmp_path, tokens_cmd="list", prefix="", kind="", long=False)
    assert "cli" not in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        _run(tmp_path, tokens_cmd="revoke", prefix="cli", digest="")
    assert e.value.code == 7


def test_prune_empty_is_ok(tmp_path, capsys):
    _run(tmp_path, tokens_cmd="prune")
    assert "0" in capsys.readouterr().out
