# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""security origin：URI 化 token 管理。"""
from __future__ import annotations

import pytest

from lectora.components.resource.types import (ERROR_CODE_MALFORMED,
                                ERROR_CODE_NOT_FOUND,
                                ERROR_CODE_UNAUTHENTICATED,
                                ERROR_CODE_UNAUTHORIZED,
                                ERROR_CODE_UNSUPPORTED)
from lectora.components.security import (DEFAULT_PERMISSIONS, RenewPolicy, TokenKind, TokenStr)
from lectora.core.session import Session
from tests.support import make_registry
from lectora.components.security.component import SecurityComponent


@pytest.fixture
def reg():
    return make_registry(builtin=True)


@pytest.fixture
def admin_factory(root_token):
    """ROOT → 管理 token 工厂（所有 token 都从 ROOT 派生）。"""
    sec = Session.current().get[SecurityComponent]()

    def make(permissions):
        return sec.derive(root_token, permissions,
                          kind=TokenKind.RUNTIME, name=None)

    return make


def _derive_uri(kind: str, name: str, perms: str, ttl: str = "") -> str:
    u = (f"get://security/tokens/derive/{kind}/{name}/"
         f"?permissions={perms}")
    if ttl:
        u += f"&ttl={ttl}"
    return u


class TestCovers:
    """``tokens/covers/@self?permissions=...`` → 该 token 是否完整覆盖这些模式。"""

    COV = "get://security/tokens/covers/@self"

    def test_self_coverage(self, reg, admin_factory):
        admin = admin_factory([self.COV, "get://content/**"])
        r = reg.resolve(f"{self.COV}?permissions=get://content/**",
                        token=str(admin))
        assert r.ok and r.data is True
        r2 = reg.resolve(
            f"{self.COV}?permissions=get://content/**,get://assets/**",
            token=str(admin))
        assert r2.ok and r2.data is False        # 缺一条 → 不算覆盖

    def test_missing_param(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/covers/@self"])
        r = reg.resolve("get://security/tokens/covers/@self", token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_MALFORMED

    def test_no_token_unauthenticated(self, reg):
        r = reg.resolve("get://security/tokens/covers/@self"
                        "?permissions=get://content/**")
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHENTICATED

    def test_needs_explicit_covers_permission(self, reg, admin_factory):
        """没被授予 ``covers/@self`` 的 token 不能问（@self 也要显式授权）。"""
        admin = admin_factory(["get://content/**"])
        r = reg.resolve("get://security/tokens/covers/@self"
                        "?permissions=get://content/**", token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED


class TestDerive:
    def test_derive_via_uri(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/derive/**",
                               "get://assets/**"])
        r = reg.resolve(
            _derive_uri("ephemeral", "sources/ns:src",
                        "get://assets/**", ttl="30"),
            token=str(admin))
        assert r.ok
        tok_str = r.data
        # 返回值是跨边界形态（TokenStr）：{kind}:{name}:{data}
        assert isinstance(tok_str, TokenStr)
        parsed = TokenStr.of(tok_str)
        assert parsed is not None
        admin_info = Session.current().get[SecurityComponent]().lookup(admin)
        assert admin_info is not None
        # URI 里的 name 是**相对调用者**的一段
        assert parsed.name == f"{admin_info.name}/sources/ns:src"
        # 新 token 可访问其申请的权限
        assert Session.current().get[SecurityComponent]().check(
            tok_str, "get://assets/cache/x.png") is None
        # kind / ttl 落库
        info = Session.current().get[SecurityComponent]().lookup(tok_str)
        assert info is not None
        assert info.kind is TokenKind.EPHEMERAL
        assert info.expires_at > 0

    def test_permissions_must_be_subset_of_caller(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/derive/**",
                               "get://assets/**"])
        r = reg.resolve(
            _derive_uri("runtime", "app", "open://assets/**"),
            token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED
        assert "超出父" in r.data["message"]

    def test_derive_root_forbidden(self, reg, admin_factory):
        """ROOT 是启动级凭证（take_root 一次性取走），不可经 URI 复制。"""
        admin = admin_factory(["get://security/tokens/derive/**"])
        r = reg.resolve(
            _derive_uri("root", "app", "get://assets/**"),
            token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNSUPPORTED
        assert "root" in r.data["message"]

    def test_bad_kind_rejected(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/derive/**"])
        r = reg.resolve(
            _derive_uri("bogus", "app", "get://assets/**"),
            token=str(admin))
        assert not r.ok
        assert r.data["code"] == "malformed"

    def test_missing_permissions_rejected(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/derive/**"])
        r = reg.resolve(
            "get://security/tokens/derive/runtime/app/**", token=str(admin))
        assert not r.ok
        assert r.data["code"] == "malformed"

    def test_zone_scoped_derive(self, reg, admin_factory):
        """划区：持 .../derive/ephemeral/sources/ 的只能在该区派生。"""
        admin = admin_factory(
            ["get://security/tokens/derive/ephemeral/sources/**",
             "get://assets/**"])
        # 区内：放行
        ok = reg.resolve(
            _derive_uri("ephemeral", "sources/ns:src",
                        "get://assets/**", ttl="10"),
            token=str(admin))
        assert ok.ok
        # 区外（other/...）：模式不匹配 → unauthorized
        denied = reg.resolve(
            _derive_uri("ephemeral", "other/xyz",
                        "get://assets/**", ttl="10"),
            token=str(admin))
        assert not denied.ok
        assert denied.data["code"] == ERROR_CODE_UNAUTHORIZED
        # 同区但不同 kind：kind 段挡住 → unauthorized
        denied2 = reg.resolve(
            _derive_uri("persistent", "sources/ns:src",
                        "get://assets/**"),
            token=str(admin))
        assert not denied2.ok
        assert denied2.data["code"] == ERROR_CODE_UNAUTHORIZED

    def test_default_token_cannot_derive(self, reg, admin_factory):
        """DEFAULT_PERMISSIONS 不含 security/ —— 派生是显式授予的能力。"""
        plain = admin_factory(DEFAULT_PERMISSIONS)
        r = reg.resolve(
            _derive_uri("runtime", "app", "get://assets/**"), token=str(plain))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED


class TestQueryTestRevoke:
    def _child(self, admin_factory):
        return Session.current().get[SecurityComponent]().derive(
            admin_factory(["get://assets/**"]),
            ["get://assets/**"], kind=TokenKind.RUNTIME,
            name="sources/ns:src")

    def _name(self, token) -> str:
        info = Session.current().get[SecurityComponent]().lookup(token)
        assert info is not None
        return info.name

    def test_query(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/query/**",
                               "get://assets/**"])
        child = self._child(admin_factory)
        r = reg.resolve(
            f"get://security/tokens/query/{self._name(child)}",
            token=str(admin))
        assert r.ok
        meta = r.data
        assert meta["name"].endswith("sources/ns:src")
        assert meta["kind"] == "runtime"
        assert "get://assets/**" in meta["permissions"]

    def test_query_unknown_token(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/query/**"])
        r = reg.resolve(
            "get://security/tokens/query/no/such/name", token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_NOT_FOUND

    def test_query_zone_scoped(self, reg, admin_factory):
        """A 区不能读 B 区。"""
        admin = admin_factory(["get://security/tokens/query/**",
                               "get://assets/**"])
        child = self._child(admin_factory)
        zone_admin = admin_factory(["get://security/tokens/query/other/**"])
        r = reg.resolve(
            f"get://security/tokens/query/{self._name(child)}",
            token=str(zone_admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED

    def test_test_op(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/test/**",
                               "get://assets/**"])
        child = self._child(admin_factory)
        name = self._name(child)
        yes = reg.resolve(
            f"get://security/tokens/test/{name}"
            f"?uri=get://assets/cache/x.png", token=str(admin))
        assert yes.ok and yes.data is True
        no = reg.resolve(
            f"get://security/tokens/test/{name}"
            f"?uri=open://assets/x.txt", token=str(admin))
        assert no.ok and no.data is False

    def test_test_missing_uri_param(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/test/**"])
        child = self._child(admin_factory)
        r = reg.resolve(
            f"get://security/tokens/test/{self._name(child)}",
            token=str(admin))
        assert not r.ok
        assert r.data["code"] == "malformed"

    def test_revoke_by_name(self, reg, admin_factory):
        sec = Session.current().get[SecurityComponent]()
        admin = admin_factory(["get://security/tokens/revoke/**",
                               "get://assets/**"])
        child = self._child(admin_factory)
        info = sec.lookup(child)
        assert info is not None
        r = reg.resolve(
            f"get://security/tokens/revoke/{info.name}", token=str(admin))
        assert r.ok and r.data is True
        # 吊销后不可再用
        d = sec.check(child, "get://assets/cache/x.png")
        assert d is not None
        # 再吊销 → False
        again = reg.resolve(
            f"get://security/tokens/revoke/{info.name}", token=str(admin))
        assert again.ok and again.data is False

    def test_revoke_name_drops_zone(self, reg, admin_factory):
        """``tokens/revoke/<name>`` 撤该名字区（含全部后代）。"""
        sec = Session.current().get[SecurityComponent]()
        admin = admin_factory(["get://security/tokens/revoke/**"])
        admin_info = sec.lookup(admin)
        assert admin_info is not None
        zone = f"{admin_info.name}/browse"
        keeper = self._child(admin_factory)          # 别的名字区
        a = sec.derive(admin, ["get://security/tokens/revoke/**"],
                       kind=TokenKind.PERSISTENT, name="browse/1")
        b = sec.derive(admin, ["get://security/tokens/revoke/**"],
                       kind=TokenKind.PERSISTENT, name="browse/2")
        r = reg.resolve(
            f"get://security/tokens/revoke/{zone}", token=str(admin))
        assert r.ok and r.data is True
        assert sec.lookup(a) is None and sec.lookup(b) is None
        assert sec.lookup(keeper) is not None        # 别的名字区不受影响
        assert sec.check(keeper, "get://assets/x") is None

    def test_revoke_by_name_needs_permission(self, reg, admin_factory):
        """撤别人的名字区也要鉴权：只有 ``@self`` 权限的 token 不能撤。"""
        sec = Session.current().get[SecurityComponent]()
        child = self._child(admin_factory)
        info = sec.lookup(child)
        assert info is not None
        caller = admin_factory(["get://security/tokens/revoke/@self"])
        r = reg.resolve(
            f"get://security/tokens/revoke/{info.name}", token=str(caller))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED
        assert sec.check(child, "get://assets/x") is None   # 未被误伤

    def test_revoke_zone_scoped(self, reg, admin_factory):
        sec = Session.current().get[SecurityComponent]()
        child = self._child(admin_factory)
        info = sec.lookup(child)
        assert info is not None
        zone_admin = admin_factory(["get://security/tokens/revoke/other/**"])
        r = reg.resolve(
            f"get://security/tokens/revoke/{info.name}", token=str(zone_admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED
        # 目标 token 未被误伤
        assert sec.check(child, "get://assets/cache/x.png") is None


class TestRenew:
    """``tokens/renew/...``：按策略延长有效期，不可续 → unauthorized。"""

    RENEW = "get://security/tokens/renew/@self"

    @staticmethod
    def _renewable(root_token, *, name: str = "browse", ttl: float = 60,
                   max_duration: float = 600,
                   max_expires_at: float = 0.0):
        """造一个可续期 token（策略平常由签发方折算，这里直接指定）。

        权限用 ``tokens/*/@self``：与内置 ``manage`` 组同款 —— 一个模式同时
        覆盖 query / renew / revoke 等单段操作。
        """
        return Session.current().get[SecurityComponent]().derive(
            root_token, ["get://assets/**", "get://security/tokens/*/@self"],
            kind=TokenKind.RUNTIME, name=name, ttl=ttl,
            renew=RenewPolicy(allowed=True, max_duration=max_duration,
                              max_expires_at=max_expires_at))

    def test_renew_self(self, reg, root_token):
        sec = Session.current().get[SecurityComponent]()
        tok = self._renewable(root_token)
        first = sec.lookup(tok)
        assert first is not None
        before = first.expires_at

        r = reg.resolve(self.RENEW, token=str(tok))
        assert r.ok
        assert r.data["renew"]["allowed"] is True
        assert r.data["expires_at"] > before
        after = sec.lookup(tok)
        assert after is not None and after.expires_at == r.data["expires_at"]

    def test_renew_path_form(self, reg, root_token, admin_factory):
        sec = Session.current().get[SecurityComponent]()
        target = self._renewable(root_token, name="sources/ns:src")
        caller = admin_factory(["get://security/tokens/renew/**"])
        first = sec.lookup(target)
        assert first is not None
        before = first.expires_at

        r = reg.resolve(f"get://security/tokens/renew/{first.name}",
                        token=str(caller))
        assert r.ok and r.data["expires_at"] > before

    def test_without_policy_is_unauthorized(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/renew/@self"])
        r = reg.resolve(self.RENEW, token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED

    def test_without_caller_token(self, reg):
        r = reg.resolve(self.RENEW)
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHENTICATED

    def test_zone_scoped(self, reg, root_token, admin_factory):
        """A 区不能续 B 区（按 URI 模式划区，与 query / revoke 同口径）。"""
        target = self._renewable(root_token, name="sources/ns:src")
        info = Session.current().get[SecurityComponent]().lookup(target)
        assert info is not None
        zone_admin = admin_factory(["get://security/tokens/renew/other/**"])
        r = reg.resolve(f"get://security/tokens/renew/{info.name}",
                        token=str(zone_admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED

    def test_query_exposes_renew(self, reg, root_token):
        tok = self._renewable(root_token, max_duration=600)
        r = reg.resolve("get://security/tokens/query/@self", token=str(tok))
        assert r.ok
        assert r.data["renew"] == {"allowed": True, "max_duration": 600.0,
                                   "max_expires_at": 0.0}

    def test_query_default_renew_is_closed(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/query/@self"])
        r = reg.resolve("get://security/tokens/query/@self", token=str(admin))
        assert r.ok
        assert r.data["renew"]["allowed"] is False


class TestSelf:
    def test_query_self(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/query/@self"])
        r = reg.resolve(
            "get://security/tokens/query/@self", token=str(admin))
        assert r.ok
        assert r.data["name"]

    def test_revoke_self(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/revoke/@self",
                               "get://assets/**"])
        r = reg.resolve(
            "get://security/tokens/revoke/@self", token=str(admin))
        assert r.ok and r.data is True
        d = Session.current().get[SecurityComponent]().check(admin, "get://assets/cache/x.png")
        assert d is not None

    def test_revoke_self_keeps_other_names(self, reg, admin_factory,
                                           root_token):
        """``revoke/@self`` 只撤自己的名字区：别的名字区不受影响。"""
        sec = Session.current().get[SecurityComponent]()
        admin = admin_factory(["get://security/tokens/revoke/@self",
                               "get://assets/**"])
        sibling = sec.derive(root_token, ["get://assets/**"],
                             kind=TokenKind.RUNTIME)
        r = reg.resolve(
            "get://security/tokens/revoke/@self", token=str(admin))
        assert r.ok and r.data is True
        assert sec.lookup(admin) is None
        assert sec.check(sibling, "get://assets/a.png") is None   # 别支仍在

    def test_test_self(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/test/@self",
                               "get://assets/**"])
        yes = reg.resolve(
            "get://security/tokens/test/@self"
            "?uri=get://assets/cache/x.png", token=str(admin))
        assert yes.ok and yes.data is True
        no = reg.resolve(
            "get://security/tokens/test/@self"
            "?uri=open://assets/x.txt", token=str(admin))
        assert no.ok and no.data is False

    def test_self_prefix_cannot_reach_others(self, reg, admin_factory):
        """只有 @self 模式的 token 不能碰别人的 token（模式天然隔离）。"""
        admin = admin_factory(["get://security/tokens/revoke/@self"])
        child = self._child_for_others(admin_factory)
        info = Session.current().get[SecurityComponent]().lookup(child)
        assert info is not None
        r = reg.resolve(
            f"get://security/tokens/revoke/{info.name}", token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED

    def test_self_prefix_cannot_query_others(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/revoke/@self"])
        r = reg.resolve(
            "get://security/tokens/query/@self", token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNAUTHORIZED

    def test_glob_self_prefix_reaches_all_self_ops(self, reg, admin_factory):
        """gitignore 通配符：``get://security/**/@self`` 覆盖任意以 @self
        结尾的操作路径。"""
        admin = admin_factory(["get://security/**/@self",
                               "get://assets/**"])
        r = reg.resolve(
            "get://security/tokens/query/@self", token=str(admin))
        assert r.ok and r.data["name"]

    def test_unknown_op_rejected(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/**"])
        r = reg.resolve(
            "get://security/tokens/explode/@self", token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNSUPPORTED

    @staticmethod
    def _child_for_others(admin_factory):
        return Session.current().get[SecurityComponent]().derive(
            admin_factory(["get://assets/**"]),
            ["get://assets/**"], kind=TokenKind.RUNTIME,
            name="sources/ns:src")

class TestDigestAddressing:
    def _child(self, sec, admin):
        return sec.derive(admin, ["get://assets/**"],
                          kind=TokenKind.PERSISTENT, name="browse")

    def test_query_by_digest_prefix(self, reg, admin_factory):
        sec = Session.current().get[SecurityComponent]()
        admin = admin_factory(["get://security/tokens/**",
                               "get://assets/**"])
        child = self._child(sec, admin)
        digest = str(child.digest())

        r = reg.resolve(
            f"get://security/tokens/query/@digest/{digest[:12]}",
            token=str(admin))
        assert r.ok, r.data["message"]
        assert r.data["digest"] == digest
        assert r.data["name"].endswith("browse")

    def test_revoke_by_digest_removed(self, reg, admin_factory):
        """撤销只按名字区：``@digest`` 不再支持（不得按枚撤销）。"""
        sec = Session.current().get[SecurityComponent]()
        admin = admin_factory(["get://security/tokens/**",
                               "get://assets/**"])
        child = self._child(sec, admin)
        digest = str(child.digest())
        r = reg.resolve(
            f"get://security/tokens/revoke/@digest/{digest[:12]}",
            token=str(admin))
        assert not r.ok
        assert r.data["code"] == ERROR_CODE_UNSUPPORTED
        assert sec.lookup(child) is not None

    def test_list_and_prune(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/**"])
        r = reg.resolve("get://security/tokens/list", token=str(admin))
        assert r.ok and isinstance(r.data, list)
        assert all("digest" in x for x in r.data)
        r2 = reg.resolve("get://security/tokens/prune", token=str(admin))
        assert r2.ok and isinstance(r2.data, int)

    def test_list_filters_by_name_zone(self, reg, admin_factory):
        """``list?name=`` 按名字区过滤：该名及其全部后代。"""
        sec = Session.current().get[SecurityComponent]()
        admin = admin_factory(["get://security/tokens/**",
                               "get://assets/**"])
        admin_info = sec.lookup(admin)
        assert admin_info is not None
        a = sec.derive(admin, ["get://assets/**"], name="zone/a")
        b = sec.derive(admin, ["get://assets/**"], name="zone/b")
        sec.derive(admin, ["get://assets/**"], name="other")
        r = reg.resolve(
            f"get://security/tokens/list?name={admin_info.name}/zone",
            token=str(admin))
        assert r.ok
        names = {x["name"] for x in r.data}
        for tok in (a, b):
            info = sec.lookup(tok)
            assert info is not None and info.name in names
        assert all(not n.endswith("/other") for n in names)

    def test_digest_not_allowed_for_derive(self, reg, admin_factory):
        admin = admin_factory(["get://security/tokens/**"])
        r = reg.resolve(
            "get://security/tokens/derive/@digest/browse/abc?permissions=x",
            token=str(admin))
        assert not r.ok
        assert r.data["code"] in (ERROR_CODE_MALFORMED, ERROR_CODE_UNSUPPORTED)
