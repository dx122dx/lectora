# -*- coding: utf-8 -*-
"""CLI 的**应用身份**（``Session.app_token``）。

环境归 ``Session``（含启动级 ROOT token）、身份归调用链。CLI 作为调用链的
起点，必须自己持有一个**由 ROOT 派生**的 runtime token 并显式传给 lib /
export —— 否则 fail-closed 之下命令什么都读不到。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.core.session import APP_PERMISSIONS, Session
from src.security import TokenKind


class TestAppRuntimeToken:
    def test_derived_from_env_root_and_cached(self, app_env):
        env = app_env()
        tok = env.app_token
        assert str(tok).startswith("runtime:app/")
        # 同一个 SecurityManager 下只派生一次
        assert env.app_token == tok

        info = Session.current().security.lookup(tok)
        assert info is not None
        assert info.kind is TokenKind.RUNTIME
        assert info.prefix == "app"
        # 父 = Session 里的 ROOT（所有 token 都从 ROOT 派生）
        assert info.parent == env.root_token.digest()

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
