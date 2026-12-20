# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""启动期身份：cli 由 ``CliComponent`` 从 ROOT 派生，占位符身份按需派生。

不变式：ROOT 由 ``SecurityComponent`` 装配时一次性取走并交 Session 私有持有；
声明了 ``@acquire_token`` 的组件在装配时按自己的权限需求从它派生；命令只收
一枚 ``token``，身份由入口按表授予。``SecurityManager`` 本身只留 digest。
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from lectora.components.cli.component import CLI_PERMISSIONS
from lectora.components.cli import Cli
from lectora.components.cli.component import CliComponent
from lectora.components.resource.permissions import PLACEHOLDER_PERMISSIONS
from lectora.components.resource.component import UriRegistryComponent
from lectora.components.security.component import SecurityComponent, acquire_token
from lectora.components.security import TokenKind
from lectora.core.session import Session, marks


class TestCliIdentity:
    def test_cli_is_management_identity(self, app_env):
        env = app_env()
        cli = env.get[CliComponent]()._token

        assert isinstance(env.get[CliComponent](), Cli)
        assert str(cli).startswith("runtime:component/cli:")
        info = env.get[SecurityComponent]().lookup(cli)
        assert info is not None
        assert info.kind is TokenKind.RUNTIME
        assert info.name == "component/cli"
        assert set(info.permissions) == set(CLI_PERMISSIONS)

        r = env.get[UriRegistryComponent]().resolve(
            "open://assets/x.txt?mode=w", token=cli)
        assert r.ok, r.data["message"]

    def test_placeholder_derived_by_component(self, app_env):
        """占位符身份由组件按 ``@acquire_token`` 声明，装配时派生。"""
        env = app_env()
        env.get[CliComponent]()              # 装配 security：ROOT 在此取走
        seen: dict[str, Any] = {}

        @marks.component("probe")
        @acquire_token(PLACEHOLDER_PERMISSIONS)
        class _Probe(marks.Component[Any]):
            def __init__(self, session, params, *, token=None):
                seen["token"] = token
                self.value = token

        assert env.register[_Probe]() is True
        try:
            env.get[_Probe]()
        finally:
            pass

        token = seen["token"]
        assert token is not None
        info = env.get[SecurityComponent]().lookup(token)
        assert info is not None
        assert info.name == "component/probe"
        assert set(info.permissions) == set(PLACEHOLDER_PERMISSIONS)

    def test_root_is_gone_after_assembly(self, app_env):
        env = app_env()
        env.get[CliComponent]()
        with pytest.raises(RuntimeError):
            env.get[SecurityComponent]().take_root()

    def test_session_exposes_no_public_root(self, app_env):
        env = app_env()
        env.get[CliComponent]()
        for name in ("root_token", "cli_token", "app_token"):
            assert not hasattr(env, name), name


class TestCliIdentityCanRead:
    def test_can_read_content(self, app_env, patch_env):
        """入口授予的身份读真实资源必须放行（CLI read / export 的前提）。"""
        env = app_env()
        token = env.get[CliComponent]()._token
        patch_env(lib=SimpleNamespace(
            get_md=lambda rel, token=None: {"path": rel, "title": "T",
                                            "body": "x", "meta": {},
                                            "is_dir": False}))
        r = env.get[UriRegistryComponent]().resolve(
            "get://content/a/b", token=token)
        assert r.ok, r.data["message"]
        assert r.data["title"] == "T"


def test_current_session_conflict_free(app_env):
    """``Session.current()`` 与传入的 env 是同一个（作用域语义不变）。"""
    env = app_env()
    assert Session.current() is env
