# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""URI 核心（Parser / ParsedURI / Resource / Response / Registry / Facade）测试。

URI 形态：``<runner>://<origin_type>/<path>``
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from lectora.facade import Facade
from lectora.components.resource.component import build_uri_registry
from lectora.components.resource.origin import FunctionOrigin
from lectora.components.resource.origins import BUILTIN_ORIGIN_RESOLVERS
from lectora.components.resource.uri import (AssetRef, ParsedURI, Parser,
                              Response, UriRegistry, parse_resource)
from lectora.components.security import TokenStr
from lectora.core.session import Session
from tests.support import make_registry
from lectora.components.resource.component import UriRegistryComponent

# =========================================================================== #
# Parser（纯语法：不碰资源）
# =========================================================================== #

class TestParser:

    def test_assets_sources(self):
        p = Parser.parse(
            "get://assets/sources/lectora:lzjluzijie/constants.json$halu.x")
        assert p.runner == "get"
        assert p.origin_type == "assets"
        assert p.path == "/sources/lectora:lzjluzijie/constants.json$halu.x"
        # 语法层不产出内容：内容在 resolve 里由 origin 产出
        assert p.content is None

    def test_assets_cache(self):
        p = Parser.parse("get://assets/cache/abc123.png")
        assert p.path == "/cache/abc123.png"
        assert p.content is None

    def test_assets_shared(self):
        p = Parser.parse(
            "get://assets/shared/foo/constants.json$halu.x")
        assert p.runner == "get"
        assert p.origin_type == "assets"
        assert p.path == "/shared/foo/constants.json$halu.x"

    def test_assets_shared_at(self):
        p = Parser.parse(
            "url-bases://assets/shared/foo/@bases?path=x.png")
        assert p.runner == "url-bases"
        assert p.path == "/shared/foo/@bases"
        assert p.query == {"path": "x.png"}

    def test_assets_raw(self):
        """category 不在白名单 → 走 raw 兜底（由 assets origin 决定）。"""
        p = Parser.parse("get://assets/legacy/path/file.bin")
        assert p.path == "/legacy/path/file.bin"

    def test_assets_at_shorthand(self):
        p = Parser.parse(
            "url-bases://assets/sources/ns:src/@halu.bases?path=x.png")
        assert p.runner == "url-bases"
        assert p.path == "/sources/ns:src/@halu.bases"
        assert p.query == {"path": "x.png"}

    def test_content(self):
        p = Parser.parse("get://content/Halu/0001/0001")
        assert p.runner == "get"
        assert p.origin_type == "content"
        assert p.path == "/Halu/0001/0001"

    def test_external(self):
        p = Parser.parse("get://external/http%3A%2F%2Fx%2Fy.png%3Fa%3D1")
        assert p.origin_type == "external"
        assert p.path == "/http%3A%2F%2Fx%2Fy.png%3Fa%3D1"

    def test_query(self):
        p = Parser.parse("url-bases://assets/cache/x?a=1&b=2&a=3")
        assert p.query == {"a": "3", "b": "2"}
        assert p.query_str == "a=1&b=2&a=3"

    def test_unknown_origin(self):
        p = Parser.parse("get://bogus/foo")
        assert p.origin_type == "bogus"
        assert not p.is_legal(BUILTIN_ORIGIN_RESOLVERS)

    def test_empty(self):
        p = Parser.parse("")
        assert p.raw == ""
        assert p.runner == ""
        assert p.origin_type == ""


# =========================================================================== #
# is_legal：runner 齐备 + origin 已注册
# =========================================================================== #

class TestIsLegal:

    def test_ok(self):
        p = Parser.parse("get://assets/cache/x.png")
        assert p.is_legal(BUILTIN_ORIGIN_RESOLVERS)

    def test_no_runner(self):
        assert not ParsedURI(runner="", origin_type="assets").is_legal(
            BUILTIN_ORIGIN_RESOLVERS)

    def test_no_origin(self):
        assert not ParsedURI(runner="get", origin_type="").is_legal(
            BUILTIN_ORIGIN_RESOLVERS)

    def test_unknown_origin(self):
        assert not Parser.parse("get://bogus/foo").is_legal(
            BUILTIN_ORIGIN_RESOLVERS)


# =========================================================================== #
# AssetRef.locate
# =========================================================================== #

class TestAssetRefLocate:

    def test_sources(self, tmp_path):
        ref = AssetRef(category="sources", key="ns:src",
                       rel="constants.json")
        got = ref.locate(tmp_path)
        assert got == (tmp_path / "local" / "sources"
                       / "ns" / "src" / "constants.json")

    def test_shared(self, tmp_path):
        ref = AssetRef(category="shared", key="foo", rel="constants.json")
        assert ref.locate(tmp_path) == (
            tmp_path / "shared" / "foo" / "constants.json")

    def test_plugins(self, tmp_path):
        ref = AssetRef(category="plugins", key="sudugu",
                       rel="urls.json")
        assert ref.locate(tmp_path) == (
            tmp_path / "local" / "plugins" / "sudugu" / "urls.json")

    def test_modules(self, tmp_path):
        ref = AssetRef(category="modules", key="sudugu:get-txt",
                       rel="meta.json")
        assert ref.locate(tmp_path) == (
            tmp_path / "local" / "modules" / "sudugu" / "get-txt"
            / "meta.json")

    def test_cache(self, tmp_path):
        ref = AssetRef(category="cache", key=None, rel="abc.png")
        assert ref.locate(tmp_path) == tmp_path / "cache" / "abc.png"

    def test_local(self, tmp_path):
        ref = AssetRef(category="local", key=None, rel="a/b.png")
        assert ref.locate(tmp_path) == tmp_path / "local" / "a" / "b.png"

    def test_raw(self, tmp_path):
        ref = AssetRef(category="raw", key=None, rel="legacy/x.bin")
        assert ref.locate(tmp_path) == tmp_path / "legacy" / "x.bin"

    def test_unknown(self, tmp_path):
        ref = AssetRef(category="xxx", key=None, rel="x")
        with pytest.raises(ValueError):
            ref.locate(tmp_path)


# =========================================================================== #
# Response
# =========================================================================== #

class TestResponse:

    def test_default_is_error(self):
        r = Response()
        assert r.kind == "error"
        assert not r.ok

    def test_ok_for_non_error(self):
        for kind in ("bytes", "url", "urls", "json",
                     "open", "content", "value"):
            assert Response(kind=kind).ok, kind

    def test_error_not_ok(self):
        from lectora.components.resource.types import ERROR_CODE_INTERNAL
        assert not Response.fail(
            ERROR_CODE_INTERNAL, "boom").ok


# =========================================================================== #
# Registry
# =========================================================================== #

class _EchoRunner:
    """把 (resource, params, token) 打包到 data。"""

    def run(self, resource, params, token=""):
        return Response(kind="value", data=(resource, params, token))


class _BoomRunner:
    def run(self, resource, params, token=""):
        raise RuntimeError("boom")


class _BadRunner:
    def run(self, resource, params, token=""):
        return "not a response"


class TestRegistry:

    def test_register_dispatch(self, tmp_path):
        reg = make_registry(builtin=False)
        stub = _EchoRunner()
        reg.register("get", "assets", stub)
        assert reg.has("get", "assets")
        assert reg.get("get", "assets") is stub
        assert reg.keys() == [("get", "assets")]

    def test_case_insensitive(self):
        reg = make_registry(builtin=False)
        reg.register("GET", "Assets", _EchoRunner())
        assert reg.has("get", "assets")

    def test_unregister(self):
        reg = make_registry(builtin=False)
        reg.register("get", "assets", _EchoRunner())
        assert reg.unregister("get", "assets")
        assert not reg.unregister("get", "assets")

    def test_unknown_combination(self, default_token):
        reg = make_registry(builtin=False)
        resp = reg.resolve("get://assets/cache/x.png", token=default_token)
        assert resp.kind == "error"
        assert "不支持" in resp.data["message"]

    def test_unknown_origin(self, default_token, make_token):
        """未知 origin 应当在**分派层**失败，故先给该 origin 授权。"""
        reg = make_registry(builtin=False)
        reg.register("get", "assets", _EchoRunner())
        tok = make_token(["get://bogus/**"], note="test")
        resp = reg.resolve("get://bogus/foo", token=tok)
        assert resp.kind == "error"
        assert "不支持" in resp.data["message"] or "未知" in resp.data["message"]

    def test_runner_exception(self, default_token, app_env):
        reg = make_registry(builtin=False)
        reg.register("get", "assets", _BoomRunner())
        app_env()
        resp = reg.resolve("get://assets/cache/x.png", token=default_token)
        assert resp.kind == "error"
        assert "boom" in resp.data["message"]

    def test_runner_bad_return(self, default_token, app_env):
        reg = make_registry(builtin=False)
        reg.register("get", "assets", _BadRunner())
        app_env()
        resp = reg.resolve("get://assets/cache/x.png", token=default_token)
        assert resp.kind == "error"
        assert "返回类型" in resp.data["message"]

    def test_params_merge(self, default_token, app_env):
        reg = make_registry(builtin=False)
        reg.register("get", "assets", _EchoRunner())
        app_env()
        app_env()
        app_env()
        resp = reg.resolve("get://assets/cache/x?a=1", token=default_token,
                           a="2", b="3")
        assert resp.ok
        _, params, _ = resp.data
        assert params == {"a": "2", "b": "3"}

    def test_uri_auto_filled(self, default_token, app_env):
        reg = make_registry(builtin=False)
        reg.register("get", "assets", _EchoRunner())
        app_env()
        app_env()
        app_env()
        app_env()
        resp = reg.resolve("get://assets/cache/x.png", token=default_token)
        assert resp.uri is not None
        assert resp.uri.raw == "get://assets/cache/x.png"


# =========================================================================== #
# Facade（身份 + invoke 逃生门）
# =========================================================================== #

class TestFacade:
    """facade **只带身份**（token），环境由 Session 资源提供。"""

    def test_invoke(self, default_token, app_env):
        reg = make_registry(builtin=False)
        reg.register("get", "assets", _EchoRunner())
        app_env()
        app_env()
        app_env()
        facade = Facade(default_token, registry=reg)
        resp = facade.invoke("get://assets/cache/x.png")
        assert resp.ok

    def test_invoke_carries_caller_token(self, default_token, app_env):
        reg = make_registry(builtin=False)
        reg.register("get", "assets", _EchoRunner())
        app_env()
        app_env()
        app_env()
        resp = Facade(default_token, registry=reg).invoke(
            "get://assets/cache/x.png")
        assert resp.ok
        _, _, tok = resp.data
        assert tok == default_token

    def test_bind_switches_identity(self, default_token, make_token, app_env):
        """bind 派生换身份的 facade（registry 不变）。"""
        reg = make_registry(builtin=False)
        reg.register("get", "assets", _EchoRunner())
        app_env()
        other = make_token(["get://assets/**"], name="other")
        f1 = Facade(default_token, registry=reg)
        f2 = f1.bind(other)
        assert f2.token == other              # 原样携带（TokenLike 不做转换）
        assert str(f2.token) == str(other)
        assert f1.token == default_token
        # 文本边界（TokenStr.of）丢掉的形态 → None（fail-closed，不炸）
        assert f1.bind(TokenStr.of("not-a-token")).token is None

    def test_invoke_with_kwargs(self, tmp_path, default_token, app_env):
        import json
        app_env(assets=tmp_path)
        d = tmp_path / "local" / "sources" / "ns" / "src"
        d.mkdir(parents=True, exist_ok=True)
        (d / "constants.json").write_text(
            json.dumps({"halu": {"bases": ["http://a"]}}),
            encoding="utf-8")
        reg = make_registry(builtin=False)
        reg.register("url-bases", "assets", _EchoRunner())
        facade = Facade(default_token, registry=reg)
        resp = facade.invoke(
            "url-bases://assets/sources/ns:src/@halu.bases", path="x.png")
        assert resp.ok
        _, params, _ = resp.data
        assert params == {"path": "x.png"}

    def test_no_registry_api(self):
        facade = Facade(None, registry=make_registry(builtin=False))
        assert not hasattr(facade, "register")
        assert not hasattr(facade, "keys")


# =========================================================================== #
# parse_resource（保持旧语义）
# =========================================================================== #

class TestParseResource:

    def test_at(self):
        assert parse_resource("@a.b") == ("constants.json", ("a", "b"))

    def test_file_dollar(self):
        assert parse_resource("c.json$a.b") == ("c.json", ("a", "b"))

    def test_dir_at(self):
        assert parse_resource("sub/@x") == ("sub/constants.json", ("x",))

    def test_dir_trailing(self):
        assert parse_resource("sub/") == ("sub/constants.json", ())

    def test_empty(self):
        assert parse_resource("") == ("constants.json", ())

    def test_plain(self):
        assert parse_resource("a/b.json") == ("a/b.json", ())


# =========================================================================== #
# 单例 + 内置注册
# =========================================================================== #

class TestDefaultRegistry:

    def test_singleton(self):
        assert Session.current().get[UriRegistryComponent]() is Session.current().get[UriRegistryComponent]()

    def test_builtins(self):
        reg = Session.current().get[UriRegistryComponent]()
        for key in (
            ("get",       "assets"),
            ("get",       "content"),
            ("get",       "external"),
            ("get",       "config"),
            ("get",       "task"),
            ("get",       "security"),
            ("get",       "contribution"),
            ("library",   "content"),
            ("read",      "assets"),
            ("open",      "assets"),
            ("json",      "assets"),
            ("url-bases", "assets"),
        ):
            assert reg.has(*key), f"{key} 未注册"


# =========================================================================== #
# ORIGIN_RESOLVERS：path + params + token → 内容（环境取 Session 资源）
# =========================================================================== #

class TestOriginResolvers:

    def test_keys(self):
        assert set(BUILTIN_ORIGIN_RESOLVERS) == {
            "assets", "content", "external", "config", "fonts",
            "task", "security", "contribution"}

    def test_assets_file(self, tmp_path, app_env):
        app_env(assets=tmp_path)
        (tmp_path / "cache").mkdir()
        (tmp_path / "cache" / "x.png").write_bytes(b"x")
        got = BUILTIN_ORIGIN_RESOLVERS["assets"]("/cache/x.png", {}, None)
        assert isinstance(got, Path)
        assert got == tmp_path / "cache" / "x.png"

    def test_assets_field_is_value(self, tmp_path, app_env):
        import json
        app_env(assets=tmp_path)
        (tmp_path / "c.json").write_text(
            json.dumps({"a": {"b": 1}}), encoding="utf-8")
        got = BUILTIN_ORIGIN_RESOLVERS["assets"]("/c.json$a.b", {}, None)
        assert got == 1          # 字段值，不是 Path

    def test_content_chapter(self, patch_env, app_env):
        app_env()
        patch_env(lib=SimpleNamespace(
            get_md=lambda rel, token="": {"path": rel, "title": "T"}))
        got = BUILTIN_ORIGIN_RESOLVERS["content"]("/Halu/0001", {}, None)
        assert isinstance(got, dict)
        assert got["path"] == "Halu/0001"

    def test_content_root_is_chapter_too(self, patch_env, app_env):
        """空 rel → 根；目录与章节同类型（由 is_dir 区分）。"""
        app_env()
        patch_env(lib=SimpleNamespace(
            get_md=lambda rel, token="": {"path": rel, "is_dir": True}))
        got = BUILTIN_ORIGIN_RESOLVERS["content"]("/", {}, None)
        assert isinstance(got, dict)
        assert got["path"] == ""
        assert got["is_dir"] is True

    def test_content_without_env_raises(self):
        """没装 Session → internal（fail-fast，不给隐式默认）。"""
        from lectora.core.session import reset_session
        from lectora.components.resource.types import ERROR_CODE_INTERNAL
        reset_session()
        try:
            BUILTIN_ORIGIN_RESOLVERS["content"]("/Halu/0001", {}, None)
        except Exception as e:          # noqa: BLE001
            assert getattr(e, "code", "") == ERROR_CODE_INTERNAL
        else:
            raise AssertionError("应当因缺少环境而失败")

    def test_external_url(self):
        got = BUILTIN_ORIGIN_RESOLVERS["external"]("/http%3A%2F%2Fx%2F", {}, None)
        assert isinstance(got, str)
        assert got == "http://x/"

    def test_bad_path_raises_valueerror(self, tmp_path, app_env):
        app_env(assets=tmp_path)
        with pytest.raises(ValueError):
            BUILTIN_ORIGIN_RESOLVERS["assets"]("/sources/only_ident", {}, None)

    def test_register_origin(self):
        reg = build_uri_registry()
        reg.register_origin(
            "dummy", FunctionOrigin(lambda path, params, token: "x"),
            owner="test")
        origin = reg.origins.get("dummy")
        assert origin is not None
        assert origin.resolve("/p", {}, None) == "x"
        assert Parser.parse("get://dummy/p").is_legal(reg.origins)
