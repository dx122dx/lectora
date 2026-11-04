# -*- coding: utf-8 -*-
"""启动期身份：入口从 ROOT 派生 cli / app，占位符身份由组件按需派生。

不变式：ROOT 由 ``Session`` 持有（``set_root_token``），声明了
``@acquire_token`` 的组件在装配时按自己的权限需求从它派生；命令只收一枚
``token``，身份由入口按表授予。``SecurityManager`` 本身只留 digest。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from lectora.cli._main import startup_tokens
from lectora.core.session import Session, install, marks
from lectora.components.resource.permissions import (APP_PERMISSIONS, CLI_PERMISSIONS,
                                      PLACEHOLDER_PERMISSIONS)
from lectora.components.security import TokenKind


class TestStartupTokens:
    def test_cli_is_management_identity(self, app_env):
        env = app_env()
        cli, _app = startup_tokens(env)

        assert str(cli).startswith("runtime:cli/")
        info = env.security.lookup(cli)
        assert info is not None
        assert info.kind is TokenKind.RUNTIME
        assert info.prefix == "cli"
        assert set(info.permissions) == set(CLI_PERMISSIONS)

        r = env.uri_registry.resolve("open://assets/x.txt?mode=w", token=cli)
        assert r.ok, r.data["message"]

    def test_app_is_readonly_child(self, app_env):
        env = app_env()
        cli, app = startup_tokens(env)

        assert str(app).startswith("runtime:app/")
        info = env.security.lookup(app)
        assert info is not None
        assert info.prefix == "app"
        assert set(info.permissions) == set(APP_PERMISSIONS)
        assert info.parent == env.security.lookup(cli).digest

        r = env.uri_registry.resolve("open://assets/x.txt?mode=w", token=app)
        assert not r.ok
        assert r.data["code"] == "unauthorized"

    def test_placeholder_derived_by_component(self, app_env):
        """占位符身份不再由入口预先派生，而是组件按 ``@acquire_token`` 声明。"""
        env = app_env()
        startup_tokens(env)                     # 先注入 ROOT
        seen: dict = {}

        @marks.field("probe", "Any")
        @marks.acquire_token(PLACEHOLDER_PERMISSIONS)
        class _Probe:
            def __init__(self, session, params, *, token=None):
                seen["token"] = token
                self.value = token

        try:
            install(Session)
            env.probe
        finally:
            marks._REGISTRY.pop("probe", None)
            if "probe" in vars(Session):
                delattr(Session, "probe")

        token = seen["token"]
        assert token is not None
        info = env.security.lookup(token)
        assert info is not None
        assert set(info.permissions) == set(PLACEHOLDER_PERMISSIONS)

    def test_root_is_gone_after_startup(self, app_env):
        env = app_env()
        startup_tokens(env)
        with pytest.raises(RuntimeError):
            env.security.take_root()

    def test_session_exposes_no_public_identity(self, app_env):
        env = app_env()
        startup_tokens(env)
        for name in ("root_token", "cli_token", "app_token"):
            assert not hasattr(env, name), name


class TestAppIdentityCanRead:
    def test_can_read_content(self, app_env, patch_env):
        """只读身份读真实资源必须放行（CLI read / export 的前提）。"""
        env = app_env()
        _cli, app = startup_tokens(env)
        patch_env(lib=SimpleNamespace(
            get_md=lambda rel, token=None: {"path": rel, "title": "T",
                                            "body": "x", "meta": {},
                                            "is_dir": False}))
        r = env.uri_registry.resolve("get://content/a/b", token=app)
        assert r.ok, r.data["message"]
        assert r.data["title"] == "T"


def test_current_session_conflict_free(app_env):
    """``Session.current()`` 与传入的 env 是同一个（作用域语义不变）。"""
    env = app_env()
    assert Session.current() is env
