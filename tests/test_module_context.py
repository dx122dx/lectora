# -*- coding: utf-8 -*-
"""``ModuleContext`` 惰性 property 测试。"""
from __future__ import annotations

import pytest

from typing import TYPE_CHECKING

from lectora.components.content.vfs import VFS
from lectora.utils.http import default_http
from lectora.utils.json_file import JsonFile
from lectora.facade import Facade
from lectora.components.module.context import ModuleContext
from lectora.core.session import Session

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from lectora.components.security import TokenLike


@pytest.fixture
def make_ctx_token(root_token, session):
    """工厂 fixture：本次执行的**身份**（由 ROOT 派生）。

    默认只授权本源的 ``constants.json``（json:// 是写路径，须显式授予）。
    """
    sec = session.security            # 夹具期取定：用例内可能已 reset_session

    def make(ns: str, name: str, *, permissions=None) -> "TokenLike":
        ns = ns or "builtin"
        p = list(permissions if permissions is not None
                 else [f"json://assets/sources/{ns}:{name}/**"])
        return sec.derive(root_token, p, note="test-constants")

    return make


@pytest.fixture
def ctx(tmp_path):
    return ModuleContext(
        vfs=VFS(tmp_path / "content"),
        http=default_http(),
    )


class TestReader:
    def test_lazy_and_cached(self, ctx):
        r1 = ctx.reader
        r2 = ctx.reader
        assert isinstance(r1, Facade)
        assert r1 is r2

    def test_uses_session_registry(self, ctx):
        assert ctx.reader._registry is Session.current().uri_registry


class TestConstants:
    """constants 走 URI：布局归 core（Session 资源），身份是显式 token。

    ModuleContext **不再持有 assets_dir**：环境未注入 / 未授权 → ``None``，
    不抛异常、不自己拼路径。
    """

    def test_none_without_env(self, tmp_path, make_ctx_token):
        """Session 未安装 → 环境缺失 → None（不是崩溃）。"""
        from lectora.core.session import reset_session
        reset_session()
        ctx = ModuleContext(
            vfs=VFS(tmp_path / "content"),
            http=default_http(),
            source_ns="builtin",
            source_name="foo",
            access_token=make_ctx_token("builtin", "foo"),
        )
        assert ctx.constants is None

    def test_none_without_source_name(self, tmp_path, app_env, make_ctx_token):
        app_env(assets=tmp_path / "assets")
        ctx = ModuleContext(
            vfs=VFS(tmp_path / "content"),
            http=default_http(),
            source_ns="ns",
            access_token=make_ctx_token("ns", ""),
        )
        assert ctx.constants is None

    def test_none_without_permission(self, tmp_path, app_env, make_ctx_token):
        """有环境但 token 未授权 json:// 该源 → None（拒绝而非回退直读）。"""
        app_env(assets=tmp_path / "assets")
        ctx = ModuleContext(
            vfs=VFS(tmp_path / "content"),
            http=default_http(),
            source_ns="ns",
            source_name="name",
            access_token=make_ctx_token(
                "ns", "name", permissions=("get://content/**",)),
        )
        assert ctx.constants is None

    def test_loaded_from_file(self, tmp_path, app_env, make_ctx_token):
        assets = tmp_path / "assets"
        d = assets / "local" / "sources" / "ns" / "name"
        d.mkdir(parents=True)
        (d / "constants.json").write_text(
            '{"image_bases": ["http://x/"]}', encoding="utf-8")
        app_env(assets=assets)

        ctx = ModuleContext(
            vfs=VFS(tmp_path / "content"),
            http=default_http(),
            source_ns="ns",
            source_name="name",
            access_token=make_ctx_token("ns", "name"),
        )
        f = ctx.constants
        assert isinstance(f, JsonFile)
        assert f["image_bases"] == ["http://x/"]
        assert ctx.constants is f              # 缓存

    def test_missing_file_returns_empty(self, tmp_path, app_env,
                                        make_ctx_token):
        app_env(assets=tmp_path / "assets")
        ctx = ModuleContext(
            vfs=VFS(tmp_path / "content"),
            http=default_http(),
            source_ns="ns",
            source_name="name",
            access_token=make_ctx_token("ns", "name"),
        )
        f = ctx.constants
        assert f is not None
        assert f.data == {}

    def test_default_ns_is_builtin(self, tmp_path, app_env, make_ctx_token):
        assets = tmp_path / "assets"
        d = assets / "local" / "sources" / "builtin" / "src1"
        d.mkdir(parents=True)
        (d / "constants.json").write_text('{"x": 1}', encoding="utf-8")
        app_env(assets=assets)

        ctx = ModuleContext(
            vfs=VFS(tmp_path / "content"),
            http=default_http(),
            source_ns="",                  # 空 → "builtin"
            source_name="src1",
            access_token=make_ctx_token("builtin", "src1"),
        )
        assert ctx.constants is not None
        assert ctx.constants["x"] == 1
