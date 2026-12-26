# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""facade.tokens → security origin 的端到端往返。

这里刻意走真 ``UriRegistry``：facade 只拼 URI，origin 只解析 URI，两边的
一致性只有真链路才能验证（纯字符串断言会漏掉"拼得出、读不回"）。
"""
from __future__ import annotations

import pytest

from lectora.components.security import RenewPolicy, TokenKind
from lectora.facade import Facade, FacadeError
from tests.support import make_registry
from lectora.components.security.component import SecurityComponent


@pytest.fixture
def reg():
    return make_registry(builtin=True)


def _admin(sec, root_token, *extra: str):
    return sec.derive(root_token, ["get://security/tokens/**", *extra],
                      kind=TokenKind.RUNTIME, name=None)


def test_query_by_name_roundtrip(session, reg, root_token):
    sec = session.get[SecurityComponent]()
    admin = _admin(sec, root_token, "get://assets/**")
    child = sec.derive(admin, ["get://assets/**"], name="child")

    view = Facade(admin, registry=reg).tokens.query(child)

    assert view["name"].endswith("/child")
    assert view["kind"] == "runtime"
    assert "get://assets/**" in view["permissions"]
    assert sec.lookup_name(view["name"]) is not None


def test_test_covers_renew_roundtrip(session, reg, root_token):
    sec = session.get[SecurityComponent]()
    admin = _admin(sec, root_token, "get://assets/**")
    child = sec.derive(
        admin, ["get://assets/**"], name="child",
        renew=RenewPolicy(allowed=True, max_duration=60))

    tokens = Facade(admin, registry=reg).tokens
    assert tokens.test(child, "get://assets/x") is True
    assert tokens.test(child, "open://assets/x?mode=w") is False
    assert tokens.covers(child, ["get://assets/**"]) is True
    assert tokens.covers(child, ["get://content/**"]) is False

    info = sec.lookup(child)
    assert info is not None
    before = info.expires_at
    renewed = tokens.renew(child)
    assert renewed["expires_at"] > before


def test_derive_with_renew_policy_roundtrip(session, reg, root_token):
    sec = session.get[SecurityComponent]()
    admin = _admin(sec, root_token, "get://assets/**")
    issued = Facade(admin, registry=reg).tokens.derive(
        TokenKind.PERSISTENT, None, ["get://assets/**"], ttl=60,
        renew=RenewPolicy(allowed=True, max_duration=60))
    info = sec.lookup(issued)
    assert info is not None
    assert info.renew.allowed is True
    assert info.renew.max_duration == 60


def test_derive_explicitly_disabled_renew_stays_disabled(session, reg,
                                                          root_token):
    sec = session.get[SecurityComponent]()
    admin = _admin(sec, root_token, "get://assets/**")
    issued = Facade(admin, registry=reg).tokens.derive(
        TokenKind.PERSISTENT, None, ["get://assets/**"], ttl=60,
        renew=RenewPolicy(allowed=False, max_duration=3600))
    info = sec.lookup(issued)
    assert info is not None
    assert info.renew.allowed is False


def test_renew_policy_rejects_non_finite_values():
    for bad in (float("nan"), float("inf"), float("-inf"), -1):
        with pytest.raises(ValueError):
            RenewPolicy(allowed=True, max_duration=bad)
        with pytest.raises(ValueError):
            RenewPolicy(allowed=True, max_expires_at=bad)


def test_derive_rejects_non_finite_ttl(session, reg, root_token):
    sec = session.get[SecurityComponent]()
    admin = _admin(sec, root_token, "get://assets/**")
    with pytest.raises(FacadeError):
        Facade(admin, registry=reg).tokens.derive(
            TokenKind.PERSISTENT, None, ["get://assets/**"],
            ttl=float("nan"))


def test_origin_derive_rejects_nan_renew_bounds(session, reg, root_token):
    sec = session.get[SecurityComponent]()
    admin = _admin(sec, root_token, "get://assets/**")
    resp = Facade(admin, registry=reg).invoke(
        "get://security/tokens/derive/persistent"
        "?permissions=get%3A%2F%2Fassets%2F**"
        "&renew=1&renew_max_expires_at=nan")
    assert not resp.ok
    assert resp.data["code"] == "malformed"


def test_derive_and_revoke_by_name_roundtrip(session, reg, root_token):
    sec = session.get[SecurityComponent]()
    admin = _admin(sec, root_token, "get://assets/**")
    tokens = Facade(admin, registry=reg).tokens

    issued = tokens.derive(TokenKind.RUNTIME, "child", ["get://assets/**"])
    info = sec.lookup(issued)
    assert info is not None
    assert info.name.endswith("/child")

    assert tokens.revoke(info.name) is True
    assert sec.lookup(issued) is None
