# -*- coding: utf-8 -*-
"""CLI 的两级身份：``Session.cli_token`` / ``Session.app_token``。

环境归 ``Session``（ROOT 只作为派生根）；CLI 命令层不直接使用 ROOT：
管理路径用 cli token，只读路径用它的子 token app token。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.core.session import Session
from src.resource.permissions import APP_PERMISSIONS, CLI_PERMISSIONS
from src.security import TokenKind


class TestCliRuntimeToken:
    def test_derived_from_root_and_cached(self, app_env):
        env = app_env()
        tok = env.cli_token
        assert str(tok).startswith("runtime:cli/")
        assert env.cli_token == tok

        info = Session.current().security.lookup(tok)
        assert info is not None
        assert info.kind is TokenKind.RUNTIME
        assert info.prefix == "cli"
        assert info.parent == env.root_token.digest()

    def test_permissions_mirror_root(self, app_env):
        """CLI 是进程所有者：能力与 ROOT 等价，但身份独立。"""
        env = app_env()
        info = Session.current().security.lookup(env.cli_token)
        assert info is not None
        assert set(info.permissions) == set(CLI_PERMISSIONS)

        r = Session.current().uri_registry.resolve(
            "open://assets/x.txt?mode=w", token=env.cli_token)
        assert r.ok, r.data["message"]


class TestAppRuntimeToken:
    def test_derived_from_cli_and_cached(self, app_env):
        env = app_env()
        tok = env.app_token
        assert str(tok).startswith("runtime:app/")
        assert env.app_token == tok

        info = Session.current().security.lookup(tok)
        assert info is not None
        assert info.kind is TokenKind.RUNTIME
        assert info.prefix == "app"
        # 父 = cli token（不是 ROOT）
        assert info.parent == env.cli_token.digest()

    def test_root_cannot_be_taken_twice(self, app_env):
        """ROOT 只经 take_root() 一次性取走（环境拿走后再无获取途径）。"""
        env = app_env()
        assert env.root_token.kind is TokenKind.ROOT
        with pytest.raises(RuntimeError):
            Session.current().security.take_root()
        assert not hasattr(Session.current().security, "root_token")

    def test_scope_is_readonly(self, app_env):
        """应用身份只带只读权限：写路径由各源 / 流水线另行派生。"""
        env = app_env()
        tok = env.app_token
        info = Session.current().security.lookup(tok)
        assert info is not None
        assert set(info.permissions) == set(APP_PERMISSIONS)
        r = Session.current().uri_registry.resolve("open://assets/x.txt?mode=w",
                                                   token=tok)
        assert not r.ok
        assert r.data["code"] == "unauthorized"

    def test_can_read_content_with_it(self, app_env, patch_env):
        """拿着它读真实资源必须放行（CLI read / export 的前提）。"""
        env = app_env()
        patch_env(lib=SimpleNamespace(
            get_md=lambda rel, token=None: {"path": rel, "title": "T",
                                            "body": "x", "meta": {},
                                            "is_dir": False}))
        r = Session.current().uri_registry.resolve("get://content/a/b",
                                                   token=env.app_token)
        assert r.ok, r.data["message"]
        assert r.data["title"] == "T"
