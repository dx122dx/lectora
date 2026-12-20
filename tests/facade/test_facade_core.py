# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Facade 的身份、逃生门与错误契约。

子域的 URI 映射在 ``test_facade_content_assets`` / ``test_facade_domains``
里逐个断言；这里只管「谁在调用、失败长什么样」。
"""
from __future__ import annotations

from typing import Any

import pytest

from lectora.facade import (Facade, FacadeBusy, FacadeError, FacadeInternal,
                        FacadeMalformed, FacadeNotFound,
                        FacadeUnauthenticated, FacadeUnauthorized,
                        FacadeUnsupported)
from lectora.components.resource.types import (ERROR_CODE_BUSY, ERROR_CODE_INTERNAL,
                                ERROR_CODE_MALFORMED, ERROR_CODE_NOT_FOUND,
                                ERROR_CODE_UNAUTHENTICATED,
                                ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNSUPPORTED)
from lectora.components.resource.uri import ParsedURI, Response
from lectora.components.security import Token, TokenKind
from lectora.components.resource.component import UriRegistryComponent


class _Recorder:
    """假 registry：记录 ``resolve`` 的入参，返回预置 Response。"""

    def __init__(self, response: Response | None = None) -> None:
        self.calls: list[tuple[str, Any, dict]] = []
        self.response = response or Response(kind="value", data="ok")

    def resolve(self, uri: str, *, token: Any = None,
                **params: Any) -> Response:
        self.calls.append((uri, token, params))
        return self.response


@pytest.fixture
def token() -> Token:
    return Token("app", "abcdefghijklmnop", TokenKind.RUNTIME)


@pytest.fixture
def rec() -> _Recorder:
    return _Recorder()


@pytest.fixture
def facade(token, rec) -> Facade:
    return Facade(token, registry=rec)


class TestIdentity:
    def test_token_is_kept_as_is(self, facade, token):
        assert facade.token is token

    def test_invoke_forwards_token_and_params(self, facade, rec, token):
        facade.invoke("get://assets/a.json$x", raw="1")
        assert rec.calls == [("get://assets/a.json$x", token, {"raw": "1"})]

    def test_invoke_does_not_raise(self, rec, token):
        rec.response = Response.fail("not_found", "没有")
        resp = Facade(token, registry=rec).invoke("get://assets/x")
        assert not resp.ok and resp.data["code"] == "not_found"

    def test_bind_switches_identity_same_registry(self, facade, rec):
        other = Token("other", "z", TokenKind.RUNTIME)
        f2 = facade.bind(other)
        assert f2 is not facade
        assert f2.token is other and facade.token is not other
        f2.assets.field("c.json", "x")
        assert rec.calls[-1][1] is other

    def test_subdomains_cached_per_facade(self, facade):
        assert facade.content is facade.content
        assert facade.assets is facade.assets
        assert facade.tokens is facade.tokens

    def test_bind_gets_fresh_subdomains(self, facade, token):
        f2 = facade.bind(token)
        assert f2.assets is not facade.assets

    def test_repr_shows_identity_with_masked_secret(self, facade):
        """``repr`` 借 ``Token.__repr__`` 打码：明文 token 不进日志。"""
        text = repr(facade)
        assert text.startswith("Facade(token=")
        assert "abcdefghijklmnop" not in text

    def test_no_registry_mutation_api(self, facade):
        assert not hasattr(facade, "register")
        assert not hasattr(facade, "keys")


class TestErrorContract:
    @pytest.mark.parametrize(("code", "kind"), [
        (ERROR_CODE_UNAUTHENTICATED, FacadeUnauthenticated),
        (ERROR_CODE_UNAUTHORIZED, FacadeUnauthorized),
        (ERROR_CODE_NOT_FOUND, FacadeNotFound),
        (ERROR_CODE_MALFORMED, FacadeMalformed),
        (ERROR_CODE_UNSUPPORTED, FacadeUnsupported),
        (ERROR_CODE_INTERNAL, FacadeInternal),
        (ERROR_CODE_BUSY, FacadeBusy),
    ])
    def test_code_maps_to_class(self, code, kind):
        resp = Response.fail(code, "消息")
        assert type(FacadeError.from_response(resp)) is kind

    def test_unknown_code_falls_back_to_base(self):
        resp = Response.fail("weird", "消息")
        assert type(FacadeError.from_response(resp)) is FacadeError

    def test_error_carries_original_response(self, rec, token):
        resp = Response.fail(ERROR_CODE_NOT_FOUND, "章节不存在",
                             origin="origin",
                             uri=ParsedURI(raw="get://content/x"))
        rec.response = resp
        with pytest.raises(FacadeNotFound) as ei:
            Facade(token, registry=rec).content.read("x")
        err = ei.value
        assert err.response is resp
        assert (err.code, err.message, err.origin) == (
            "not_found", "章节不存在", "origin")
        assert err.uri == "get://content/x"
        assert "get://content/x" in str(err)

    def test_error_without_uri_still_readable(self):
        err = FacadeError.from_response(Response.fail("malformed", "坏了"))
        assert err.uri == "" and err.code == "malformed"
        assert str(err).startswith("malformed：坏了")

    def test_local_error_same_family(self):
        err = FacadeError.local(ERROR_CODE_MALFORMED, "参数不对")
        assert isinstance(err, FacadeMalformed)
        assert err.code == "malformed" and err.uri == ""
        assert err.origin == "facade"


class TestEnvironment:
    def test_default_registry_comes_from_session(self, session, token):
        """省略 registry → 构造期不碰环境，首次使用时才取。"""
        facade = Facade(token)
        assert facade._registry is None          # 构造期不碰环境
        assert facade.registry is session.get[UriRegistryComponent]()
