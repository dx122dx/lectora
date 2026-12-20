# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""SecurityManager 派生与续期：子集约束 / TTL / 续期收敛。"""
from __future__ import annotations

import time
import weakref
from typing import Any, cast

import pytest

from lectora.components.resource.types import (ERROR_CODE_UNAUTHENTICATED,
                                ERROR_CODE_UNAUTHORIZED)
from lectora.components.security import (DEFAULT_PERMISSIONS, ROOT_PERMISSIONS, RenewPolicy,
                          SecurityManager, Token, TokenDigest, TokenKind,
                          TokenStr)

# 每个 manager 的 ROOT（take_root 一次性取得）；测试内按 manager 缓存复用
_ROOTS: "weakref.WeakKeyDictionary[SecurityManager, Token]" = \
    weakref.WeakKeyDictionary()

from tests.components.security._security_support import (  # noqa: F401
    _mint, _renewable, _root,
)




class TestDerive:
    def _parent(self, sec):
        return _mint(sec, ["get://assets/**", "json://assets/sources/ns:s/**"])

    def test_subset_allowed(self):
        sec = SecurityManager()
        parent = self._parent(sec)
        child = sec.derive(parent, ["json://assets/sources/ns:s/**"],
                           kind=TokenKind.PERSISTENT, name="sources/ns:s")
        assert sec.check(child, "json://assets/sources/ns:s/c.json") is None
        # 子 token 不能越出自己申请的范围
        d = sec.check(child, "get://assets/cache/x.png")
        assert d is not None

    def test_subset_violation_raises(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"])
        with pytest.raises(ValueError, match="超出父"):
            sec.derive(parent, ["open://assets/**"],
                       kind=TokenKind.EPHEMERAL, name="app", ttl=10)

    def test_derive_from_unknown_parent_raises(self):
        sec = SecurityManager()
        unknown = TokenStr.of("runtime:app:nope")       # 形态合法但未登记
        with pytest.raises(ValueError, match="父 token"):
            sec.derive(unknown, ["get://assets/**"],
                       kind=TokenKind.EPHEMERAL, name="app", ttl=10)

    def test_derive_without_parent_raises(self):
        sec = SecurityManager()
        with pytest.raises(ValueError, match="父 token"):
            sec.derive(None, ["get://assets/**"])

    def test_ttl_not_later_than_parent(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       ttl=10)
        with pytest.raises(ValueError, match="TTL"):
            sec.derive(parent, ["get://assets/**"],
                       kind=TokenKind.EPHEMERAL, name="app", ttl=3600)

    def test_child_parent_digest_recorded(self):
        sec = SecurityManager()
        parent = self._parent(sec)
        child = sec.derive(parent, ["get://assets/**"],
                           kind=TokenKind.PERSISTENT, name="sources/ns:s")
        info = sec.lookup(child)
        assert info is not None
        assert isinstance(info.parent, TokenDigest)
        assert info.parent == parent.digest()
        assert info.kind is TokenKind.PERSISTENT

    def test_granted_subset_uses_glob_grants(self):
        """父持通配符授权时，子权限照常收敛（root 不需要特判）。"""
        sec = SecurityManager()
        root = _root(sec)
        wanted = ["open://assets/sources/ns:s/**", "json://assets/x/**",
                  "get://secret/**"]
        assert sec.granted_subset(root, wanted) == tuple(wanted)
        narrow = _mint(sec, ["get://content/**"])
        assert sec.granted_subset(
            narrow, ["get://content/a/**", "get://assets/**"]) == \
            ("get://content/a/**",)



class TestEphemeral:
    def test_expires(self):
        sec = SecurityManager()
        tok = _mint(sec, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                    ttl=0.05)
        assert sec.check(tok, "get://assets/cache/x.png") is None
        time.sleep(0.08)
        d = sec.check(tok, "get://assets/cache/x.png")
        assert d is not None and d.code == ERROR_CODE_UNAUTHORIZED
        assert "过期" in d.message
        # 过期后自动清理
        assert sec.lookup(tok) is None

    def test_bad_ttl_rejected(self):
        sec = SecurityManager()
        root = _root(sec)
        with pytest.raises(ValueError):
            sec.derive(root, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       ttl=0)
        with pytest.raises(ValueError):
            sec.derive(root, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       ttl=-1)



# --------------------------------------------------------------------------- #
# 派生收敛 / TTL 继承 / 鉴权串解码 / 覆盖判定
# --------------------------------------------------------------------------- #

class TestDerivePatternSubset:
    """子权限必须是"模式被模式覆盖"——不能拿子模式当字面串钻空子。"""

    def test_star_cannot_escalate_to_double_star(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://content/*"], kind=TokenKind.EPHEMERAL)
        with pytest.raises(ValueError, match="超出父 token 授权范围"):
            sec.derive(parent, ["get://content/**"],
                       kind=TokenKind.EPHEMERAL, name="app")

    def test_real_subset_still_allowed(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://content/*"], kind=TokenKind.EPHEMERAL)
        child = sec.derive(parent, ["get://content/x"],
                           kind=TokenKind.EPHEMERAL, name="app")
        assert sec.check(child, "get://content/x") is None

    def test_granted_subset_rejects_escalation(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://content/*"], kind=TokenKind.EPHEMERAL)
        assert sec.granted_subset(parent, ["get://content/**"]) == ()
        assert sec.granted_subset(parent, ["get://content/x"]) == \
            ("get://content/x",)



class TestDeriveTtlInheritance:
    def test_ttl_none_inherits_parent_expiry(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       ttl=30)
        child = sec.derive(parent, ["get://assets/**"],
                           kind=TokenKind.EPHEMERAL, name="app")
        p_info = sec.lookup(parent)
        c_info = sec.lookup(child)
        assert p_info is not None and c_info is not None
        assert c_info.expires_at > 0            # 派生不得把「不过期」放大给子
        assert c_info.expires_at <= p_info.expires_at + 1e-3

    def test_ttl_none_of_eternal_parent_stays_eternal(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"], kind=TokenKind.RUNTIME)
        child = sec.derive(parent, ["get://assets/**"],
                           kind=TokenKind.RUNTIME, name="app")
        info = sec.lookup(child)
        assert info is not None and info.expires_at == 0.0



class TestNormRequestDecodes:
    """鉴权串必须与 origin 实际消费的（解码后）内容同源。"""

    def test_percent_encoded_slash_decoded(self):
        assert SecurityManager._norm_request(
            "get://security/tokens/revoke/a%2Fb") == \
            "get://security/tokens/revoke/a/b"

    def test_single_segment_pattern_not_bypassed(self):
        sec = SecurityManager()
        tok = _mint(sec, ["get://security/tokens/revoke/*"],
                    kind=TokenKind.RUNTIME)
        # 解码后是两段 → 单段模式不覆盖（按 %2F 字面串判定会放行）
        assert sec.check(tok, "get://security/tokens/revoke/a%2Fb") is not None
        assert sec.check(tok, "get://security/tokens/revoke/zone") is None



class TestRenew:
    """只有带策略的 token 能续；新过期时间单调不减且被绝对上限封顶。"""

    def test_default_policy_is_not_renewable(self):
        sec = SecurityManager()
        tok = _mint(sec, DEFAULT_PERMISSIONS, kind=TokenKind.PERSISTENT,
                    name="browse", ttl=60)
        info = sec.lookup(tok)
        assert info is not None and info.renew == RenewPolicy()
        assert sec.renew(tok) is None

    def test_extend_and_survive_restart(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _renewable(sec)
        first = sec.lookup(tok)
        assert first is not None
        old = first.expires_at

        info = sec.renew(tok)
        assert info is not None and info.expires_at > old

        sec2 = SecurityManager(persist_path=path)          # 重启读回
        got = sec2.lookup(tok)
        assert got is not None
        assert got.expires_at == info.expires_at
        assert got.renew == RenewPolicy(allowed=True, max_duration=600.0)

    def test_two_renewals_never_shrink(self):
        sec = SecurityManager()
        tok = _renewable(sec)
        first = sec.renew(tok)
        second = sec.renew(tok)
        assert first is not None and second is not None
        assert second.expires_at >= first.expires_at

    def test_capped_by_max_expires_at(self):
        sec = SecurityManager()
        cap = time.time() + 90
        tok = _renewable(sec, ttl=30, max_duration=600, max_expires_at=cap)
        info = sec.renew(tok)
        assert info is not None
        assert info.expires_at == pytest.approx(cap, abs=1e-6)

    def test_refused_after_cap(self):
        sec = SecurityManager()
        cap = time.time() + 0.05
        tok = _renewable(sec, ttl=300, max_duration=600, max_expires_at=cap)
        assert sec.renew(tok) is not None
        time.sleep(0.06)
        assert sec.renew(tok) is None

    def test_refused_when_expired(self):
        sec = SecurityManager()
        tok = _renewable(sec, ttl=0.01)
        time.sleep(0.05)
        assert sec.renew(tok) is None

    def test_refused_leaves_state_untouched(self, tmp_path):
        """被拒时既不改进程内过期时间，也不写盘。"""
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _mint(sec, DEFAULT_PERMISSIONS, kind=TokenKind.PERSISTENT,
                    name="browse", ttl=60)               # 未授予续期
        first = sec.lookup(tok)
        assert first is not None
        before = first.expires_at
        stamped = path.read_text(encoding="utf-8")
        assert sec.renew(tok) is None
        again = sec.lookup(tok)
        assert again is not None and again.expires_at == before
        assert path.read_text(encoding="utf-8") == stamped

    def test_root_never_renewable(self):
        sec = SecurityManager()
        root = _root(sec)
        info = sec.lookup(root)
        assert info is not None
        info.renew = RenewPolicy(allowed=True, max_duration=600)  # 硬挂也不给续
        assert sec.renew(root) is None

    def test_unknown_target_refused(self):
        sec = SecurityManager()
        assert sec.renew(None) is None
        assert sec.renew(TokenStr.of("persistent:browse/nosuchtoken")) is None

    def test_zero_max_duration_is_refused(self):
        sec = SecurityManager()
        tok = _renewable(sec, max_duration=0.0)
        assert sec.renew(tok) is None

    def test_negative_policy_rejected(self):
        with pytest.raises(ValueError, match="不接受负值"):
            RenewPolicy(allowed=True, max_duration=-1)



class TestDeriveRenewConvergence:
    """父有期限时，子的续期上限不得越界（与 TTL 同一条"派生不得放大"）。"""

    def test_beyond_parent_raises(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       ttl=100)
        with pytest.raises(ValueError, match="续期上限不得晚于父 token"):
            sec.derive(parent, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       name="app",
                       renew=RenewPolicy(allowed=True, max_duration=10,
                                         max_expires_at=time.time() + 1000))

    def test_unbounded_counts_as_beyond(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       ttl=100)
        with pytest.raises(ValueError, match="续期上限不得晚于父 token"):
            sec.derive(parent, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       name="app",
                       renew=RenewPolicy(allowed=True, max_duration=10))

    def test_within_parent_allowed(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       ttl=100)
        child = sec.derive(parent, ["get://assets/**"],
                           kind=TokenKind.EPHEMERAL, name="app",
                           renew=RenewPolicy(allowed=True, max_duration=10,
                                             max_expires_at=time.time() + 50))
        info = sec.lookup(child)
        assert info is not None and info.renew.allowed is True

    def test_eternal_parent_accepts_unbounded(self):
        sec = SecurityManager()
        child = sec.derive(_root(sec), ["get://assets/**"],
                           kind=TokenKind.PERSISTENT, name="browse",
                           renew=RenewPolicy(allowed=True, max_duration=60))
        info = sec.lookup(child)
        assert info is not None and info.renew.max_expires_at == 0.0
