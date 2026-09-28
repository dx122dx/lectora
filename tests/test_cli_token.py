# -*- coding: utf-8 -*-
"""CLI 的**应用身份**（``app_runtime_token``）。

阶段 B 终态：环境归 ``AppContext``（含启动级 ROOT token）、身份归调用链。
CLI 作为调用链的起点，必须自己持有一个**由 ROOT 派生**的 runtime token 并
显式传给 lib / export —— 否则 fail-closed 之下命令什么都读不到。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.cli._lib import _APP_PERMISSIONS, app_runtime_token
from src.resource.uri import get_default_registry
from src.security import TokenKind, get_default_security


@pytest.fixture(autouse=True)
def _reset_cache():
    import src.cli._lib as L
    saved = L._app_token
    L._app_token = None
    yield
    L._app_token = saved


class TestAppRuntimeToken:
    def test_derived_from_env_root_and_cached(self, app_env):
        env = app_env()
        tok = app_runtime_token()
        assert str(tok).startswith("runtime:app/")
        # 同一个 SecurityManager 下只派生一次
        assert app_runtime_token() == tok

        info = get_default_security().lookup(tok)
        assert info is not None
        assert info.kind is TokenKind.RUNTIME
        assert info.prefix == "app"
        # 父 = AppContext 里的 ROOT（所有 token 都从 ROOT 派生）
        assert info.parent == env.root_token.digest()

    def test_root_cannot_be_taken_twice(self, app_env):
        """ROOT 只经 take_root() 一次性取走（环境拿走后再无获取途径）。"""
        env = app_env()
        assert env.root_token.kind is TokenKind.ROOT
        with pytest.raises(RuntimeError):
            get_default_security().take_root()
        assert not hasattr(get_default_security(), "root_token")

    def test_scope_is_readonly(self, app_env):
        """应用身份只带只读权限：写路径由各源 / 流水线另行派生。"""
        app_env()
        tok = app_runtime_token()
        info = get_default_security().lookup(tok)
        assert info is not None
        assert set(info.permissions) == set(_APP_PERMISSIONS)
        r = get_default_registry().resolve("open://assets/x.txt?mode=w",
                                          token=tok)
        assert not r.ok
        assert r.data["code"] == "unauthorized"

    def test_can_read_content_with_it(self, app_env, patch_env):
        """拿着它读真实资源必须放行（CLI read / export 的前提）。"""
        app_env()
        patch_env(lib=SimpleNamespace(
            get_md=lambda rel, token=None: {"path": rel, "title": "T",
                                            "body": "x", "meta": {},
                                            "is_dir": False}))
        r = get_default_registry().resolve("get://content/a/b",
                                           token=app_runtime_token())
        assert r.ok, r.data["message"]
        assert r.data["title"] == "T"
