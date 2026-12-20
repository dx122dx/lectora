# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""tokens CLI：issue/list/info/revoke/prune（URI + 入口授予的管理身份）。"""
from __future__ import annotations

import argparse
import json

import pytest

from lectora.components.security import TokenKind, TokenStr
from tests.support import find_node, make_session
from lectora.core.session import session_scope
from lectora.components.cli.component import CliComponent


def _run(tmp_path, action, **kw):
    sess = make_session(tmp_path)
    args = argparse.Namespace(**kw)
    with session_scope(sess, global_fallback=True):
        find_node(sess.get[CliComponent](), "tokens", action).run(args)


def _issue(tmp_path, capsys, print_to="console", name="test"):
    _run(tmp_path, "issue", kind="persistent", name=name,
         permissions="get://assets/**", ttl=None, note="unit",
         print_to=print_to)
    return capsys.readouterr().out.strip().splitlines()[-1]


def _digest(tmp_path) -> str:
    raw = json.loads((tmp_path / "data" / "lock" / "tokens.json")
                     .read_text(encoding="utf-8"))
    return raw[0]["digest"]


def test_issue_list_info_revoke(tmp_path, capsys):
    token = _issue(tmp_path, capsys, print_to="console")
    parsed = TokenStr.of(token)
    assert parsed is not None
    assert parsed.kind is TokenKind.PERSISTENT
    # --name 是相对签发节点身份的一段
    assert parsed.name == "component/cli/tokens/issue/test"

    _run(tmp_path, "list", name="", kind="", long=False)
    out = capsys.readouterr().out
    assert "component/cli/tokens/issue/test" in out and "persistent" in out

    _run(tmp_path, "info", digest=_digest(tmp_path)[:12])
    out = capsys.readouterr().out
    assert "digest" in out and "get://assets/**" in out

    _run(tmp_path, "revoke", name=parsed.name)
    capsys.readouterr()
    _run(tmp_path, "list", name="", kind="", long=False)
    assert "没有 token" in capsys.readouterr().out


def test_issue_to_file_refuses_overwrite(tmp_path, capsys):
    path = tmp_path / "token.txt"
    _issue(tmp_path, capsys, print_to=str(path), name="first")
    assert path.is_file()
    with pytest.raises(SystemExit) as e:
        _issue(tmp_path, capsys, print_to=str(path), name="second")
    assert e.value.code == 2


def test_internal_tokens_are_hidden_and_protected(tmp_path, capsys):
    _run(tmp_path, "list", name="", kind="", long=False)
    assert "component/cli" not in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        _run(tmp_path, "revoke", name="component/cli")
    assert e.value.code == 7


def test_prune_empty_is_ok(tmp_path, capsys):
    _run(tmp_path, "prune")
    assert "0" in capsys.readouterr().out
