# -*- coding: utf-8 -*-
"""SecurityManager token 契约测试。

覆盖：TokenStr 格式与 TokenDigest 口径、四类语义、派生子集约束
（唯一发放入口 ``derive``，**所有 token 都从 ROOT 派生**）、TTL 不晚于父、
gitignore 风格通配符权限、过期自动失效、fail-closed、
persistent 落盘（digest+元数据）、token 续期（策略与绝对上限）。
"""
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


def _root(sec: SecurityManager) -> Token:
    """取该 manager 的 ROOT（唯一入口 ``take_root()``，只调用一次）。"""
    tok = _ROOTS.get(sec)
    if tok is None:
        tok = sec.take_root()
        _ROOTS[sec] = tok
    return tok


def _mint(sec: SecurityManager, permissions, **kw) -> Token:
    """由 ROOT 派生一个 token（所有 token 都从 ROOT 派生）。"""
    return sec.derive(_root(sec), permissions, **kw)


class TestTokenTypes:
    """Token / TokenStr / TokenDigest 三种形态的职责与互转。"""

    def test_str_round_trips_via_token_str(self):
        tok = _mint(SecurityManager(), ["get://assets/**"],
                    prefix="sources/ns:src")
        s = str(tok)
        assert isinstance(s, str)
        back = TokenStr(s)                      # 构造即校验
        assert back.prefix == "sources/ns:src"
        assert back.data == tok.data
        assert back.kind is TokenKind.RUNTIME
        assert str(back) == s

    def test_prefix_may_contain_slash(self):
        tok = _mint(SecurityManager(), ["get://assets/**"],
                    prefix="sources/lgqm.halu.lu:lzjluzijie")
        parsed = TokenStr(str(tok))
        assert parsed.prefix == "sources/lgqm.halu.lu:lzjluzijie"
        assert parsed.data == tok.data

    def test_digest_is_raw_bytes_blake2b(self):
        import hashlib
        tok = _mint(SecurityManager(), ["get://assets/**"])
        expect = hashlib.blake2b(str(tok).encode("utf-8"),
                                 digest_size=32).hexdigest()
        d = tok.digest()
        assert isinstance(d, TokenDigest)
        assert d == expect
        # Token 对象与 str(token) 的 digest 一致（跨边界形态可比）
        assert d == Token(prefix=tok.prefix, data=tok.data,
                          kind=tok.kind).digest()

    def test_token_str_of_is_the_text_boundary(self):
        """文本 → token 的唯一入口；空 / 非法形态 → ``None``（fail-closed）。"""
        tok = _mint(SecurityManager(), ["get://assets/**"])
        assert TokenStr.of(str(tok)) == str(tok)
        assert TokenStr.of(tok) == str(tok)     # Token 也接受
        assert TokenStr.of(TokenStr(str(tok))) == str(tok)
        assert TokenStr.of("") is None
        assert TokenStr.of(None) is None
        assert TokenStr.of("no-slash-token") is None
        assert TokenStr.of("bogus:app/x") is None       # 未知 kind

    def test_token_digest_of_takes_token_like_only(self):
        tok = _mint(SecurityManager(), ["get://assets/**"])
        assert TokenDigest.of(tok) == tok.digest()
        assert TokenDigest.of(TokenStr(str(tok))) == tok.digest()
        # 裸 str 不是 TokenLike：拒绝（不做"直接 hash 裸串"）
        with pytest.raises(TypeError):
            TokenDigest.of("junk")          # type: ignore[arg-type]
        assert isinstance(tok.digest(), TokenDigest)

    def test_bad_prefix_rejected(self):
        sec = SecurityManager()
        root = _root(sec)
        with pytest.raises(ValueError):
            sec.derive(root, ["get://assets/**"], prefix="")
        with pytest.raises(ValueError):
            sec.derive(root, ["get://assets/**"], prefix="../escape")

    def test_default_zone_and_kind(self):
        tok = _mint(SecurityManager(), ["get://assets/**"])
        assert tok.prefix == "app"
        assert tok.kind is TokenKind.RUNTIME


class TestFailClosed:
    def test_no_token_denies(self):
        sec = SecurityManager()
        d = sec.check(None, "get://assets/cache/x.png")
        assert d is not None and d.code == ERROR_CODE_UNAUTHENTICATED

    def test_unknown_token_denies(self):
        sec = SecurityManager()
        _mint(sec, DEFAULT_PERMISSIONS)
        unknown = TokenStr.of("runtime:app/bogus")      # 形态合法但未登记
        d = sec.check(unknown, "get://assets/cache/x.png")
        assert d is not None and d.code == ERROR_CODE_UNAUTHENTICATED

    def test_malformed_text_is_dropped_at_boundary(self):
        """形态非法在边界（``TokenStr.of``）就变成 None → 未认证。"""
        sec = SecurityManager()
        _mint(sec, DEFAULT_PERMISSIONS)
        assert TokenStr.of("no-slash-token") is None
        d = sec.check(TokenStr.of("no-slash-token"), "get://assets/cache/x.png")
        assert d is not None and d.code == ERROR_CODE_UNAUTHENTICATED

    def test_permission_mismatch_denies(self):
        sec = SecurityManager()
        tok = _mint(sec, ["get://assets/**"])
        d = sec.check(tok, "open://assets/x.txt?mode=w")
        assert d is not None and d.code == ERROR_CODE_UNAUTHORIZED
        assert "未授权" in d.message

    def test_allowed_permission_passes(self):
        sec = SecurityManager()
        tok = _mint(sec, DEFAULT_PERMISSIONS)
        assert sec.check(tok, "get://assets/cache/x.png") is None
        assert sec.check(tok, "url-bases://assets/sources/ns:s/@k?path=a") \
            is None

    def test_security_ops_need_explicit_grant(self):
        """派生 / 查询 / 吊销是显式授予的能力，默认 token 一律没有。"""
        sec = SecurityManager()
        tok = _mint(sec, DEFAULT_PERMISSIONS)
        assert sec.check(
            tok, "get://security/tokens/revoke/@self") is not None


class TestRoot:
    """ROOT 只是持有 ROOT_PERMISSIONS 通配符授权的普通 token（无 kind 特判），
    但取得途径**只有一次性** ``take_root()`` —— manager 不留重复获取入口。"""

    def test_take_root_is_one_shot(self):
        sec = SecurityManager()
        root = sec.take_root()
        assert root.kind is TokenKind.ROOT
        assert root.prefix == "root"
        # 第二次取 → 抛错（不存在"再次获取 ROOT"的途径）
        with pytest.raises(RuntimeError):
            sec.take_root()
        # 也没有别的公开入口能拿到 root
        assert not hasattr(sec, "root_token")
        assert not hasattr(sec, "request_root")

    def test_root_permissions_are_the_glob_contract(self):
        sec = SecurityManager()
        info = sec.lookup(_root(sec))
        assert info is not None
        assert tuple(ROOT_PERMISSIONS) == info.permissions
        assert "*://**" in info.permissions
        # 表里只有 digest 口径的元数据，没有可重建 token 的 data
        assert not hasattr(info, "data")

    def test_root_can_be_used_directly(self):
        """取消特判：root 直接过 check（不再"只用于派生"）。"""
        sec = SecurityManager()
        root = _root(sec)
        for uri in ("get://assets/cache/x.png",
                    "get://content/a/b",
                    "open://assets/sources/ns:s/x.json?mode=w",
                    "library://content/?query=children",
                    "get://security/tokens/derive?permissions=get://assets/**"):
            assert sec.check(root, uri) is None, uri

    def test_root_derives_anything(self):
        sec = SecurityManager()
        root = _root(sec)
        tok = sec.derive(root, ["open://assets/sources/ns:s/**"],
                         kind=TokenKind.EPHEMERAL, prefix="sources/ns:s",
                         ttl=60)
        assert sec.check(tok, "open://assets/sources/ns:s/x.json") is None

    def test_root_kind_cannot_be_derived(self):
        """没有"再造一枚 root"的途径：kind=root 不可派生。"""
        sec = SecurityManager()
        root = _root(sec)
        with pytest.raises(ValueError, match="root"):
            sec.derive(root, ["get://assets/**"], kind=TokenKind.ROOT,
                       prefix="root2")
        # 从 ROOT 派生普通 token 照常
        tok = sec.derive(root, ["get://assets/**"])
        assert sec.check(tok, "get://assets/cache/x.png") is None

    def test_derived_token_scope_is_exactly_what_it_asked(self):
        """子 token 的授权范围 = 点名的那几种，不随父的通配符变大。"""
        sec = SecurityManager()
        root = _root(sec)
        tok = sec.derive(root, ["get://assets/cache/**"], prefix="cache-only")
        assert sec.check(tok, "get://assets/cache/x.png") is None
        assert sec.check(tok, "get://assets/local/x.png") is not None


class TestGlobPatterns:
    """gitignore 风格通配符权限（``*`` 不跨 ``/``；``**`` 跨；整串 fullmatch）。"""

    CASES = [
        # pattern, uri, want
        ("*://**", "get://assets/cache/x.png", True),
        ("*://**", "library://content/a/b", True),
        ("*://**", "url-bases://assets/sources/ns:s/@k", True),
        ("*://**", "read://assets/a.txt", True),
        ("get://content/**", "get://content/a/b/c", True),
        ("get://content/**", "get://content/", True),
        ("get://content/**", "get://content", False),   # 无尾斜杠不在内
        ("get://content/**", "get://assets/x", False),
        ("get://security/tokens/*/@self", "get://security/tokens/revoke/@self",
         True),
        ("get://security/tokens/*/@self",
         "get://security/tokens/query/a/@self", False),
        ("get://security/tokens/*/@self",
         "get://security/tokens/revoke/@other", False),
        ("get://security/**/@self", "get://security/tokens/query/@self", True),
        ("get://security/**/@self", "get://security/x/y/@self", True),
        ("get://security/**/@self", "get://security/tokens/query", False),
        ("get://assets/**", "get://assets", False),     # 无隐式目录语义
        ("get://assets/**", "get://assets/", True),
        ("get://assets/**", "get://assets/cache/x.png", True),
        ("get://assets/**", "get://assetsx/cache", False),   # 兄弟目录不误伤
        # 没有隐式"前缀"覆盖：``xxx/`` 只匹配它自己
        ("get://assets/", "get://assets/", True),
        ("get://assets/", "get://assets/cache/x.png", False),
    ]

    @pytest.mark.parametrize("pattern,uri,want", CASES)
    def test_pattern(self, pattern, uri, want):
        sec = SecurityManager()
        tok = _mint(sec, [pattern])
        assert (sec.check(tok, uri) is None) is want

    def test_double_star_crosses_slash_single_star_does_not(self):
        sec = SecurityManager()
        one = _mint(sec, ["get://assets/*/x"])
        deep = _mint(sec, ["get://assets/**/x"])
        assert sec.check(one, "get://assets/cache/x") is None
        assert sec.check(one, "get://assets/local/a/x") is not None
        assert sec.check(deep, "get://assets/local/a/x") is None

    def test_no_implicit_directory_semantics(self):
        """没有隐式"目录/前缀"覆盖：``get://content/*`` 只匹配一段。"""
        sec = SecurityManager()
        tok = _mint(sec, ["get://content/*"])
        assert sec.check(tok, "get://content/a") is None
        assert sec.check(tok, "get://content/a/b/c") is not None  # 要 ** 才行
        assert sec.check(tok, "get://content") is not None
        assert sec.check(tok, "get://contentx/a") is not None   # 不误伤兄弟

    def test_question_mark_single_char(self):
        sec = SecurityManager()
        tok = _mint(sec, ["get://assets/local/x?.png"])
        assert sec.check(tok, "get://assets/local/x1.png") is None
        assert sec.check(tok, "get://assets/local/x12.png") is not None


class TestNegation:
    """否定权限（``!pattern``）：否定优先于允许；未指定默认拒绝。"""

    def test_deny_beats_allow(self):
        sec = SecurityManager()
        tok = _mint(sec, ["get://content/**", "!get://content/secret/**"])
        assert sec.check(tok, "get://content/a/b") is None
        denial = sec.check(tok, "get://content/secret/x")
        assert denial is not None and "否定" in denial.message

    def test_unspecified_still_denied(self):
        sec = SecurityManager()
        tok = _mint(sec, ["get://content/**", "!get://content/secret/**"])
        assert sec.check(tok, "get://assets/x") is not None

    def test_norm_strips_space_after_bang(self):
        sec = SecurityManager()
        tok = _mint(sec, ["get://content/**", "!  get://content/secret/**"])
        info = sec.lookup(tok)
        assert info is not None
        assert info.permissions[-1] == "!get://content/secret/**"
        assert sec.check(tok, "get://content/secret/x") is not None

    def test_lone_bang_dropped(self):
        sec = SecurityManager()
        tok = _mint(sec, ["!", "get://content/**"])
        info = sec.lookup(tok)
        assert info is not None
        assert info.permissions == ("get://content/**",)

    def test_child_inherits_parent_denial(self):
        """子 token 不能借派生甩掉父的否定（安全关键）。"""
        sec = SecurityManager()
        parent = _mint(sec, ["get://content/**", "!get://content/secret/**"])
        child = sec.derive(parent, ["get://content/**"], prefix="child")
        assert sec.check(child, "get://content/a") is None
        assert sec.check(child, "get://content/secret/x") is not None

    def test_negation_always_allowed_in_derive(self):
        """否定项只收紧权限 → 派生时不需要父授予。"""
        sec = SecurityManager()
        parent = _mint(sec, ["get://content/**"])
        child = sec.derive(parent, ["get://content/**", "!get://content/x/**"],
                           prefix="child")
        assert sec.check(child, "get://content/x/1") is not None

    def test_granted_subset_keeps_negation(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://content/**"])
        got = sec.granted_subset(parent, ["open://assets/**",
                                          "!get://content/x/**"])
        assert got == ("!get://content/x/**",)


class TestCovers:
    """覆盖判定：给定模式列表是否被该 token 完整覆盖（保守：证明不了即 False）。"""

    def _tok(self, sec, perms):
        return _mint(sec, perms, prefix="cov")

    def test_same_pattern_covered(self):
        sec = SecurityManager()
        tok = self._tok(sec, ["get://content/**"])
        assert sec.covers(tok, ["get://content/**"]) is True

    def test_root_covers_everything(self):
        sec = SecurityManager()
        assert sec.covers(_root(sec), ["get://content/**",
                                       "get://assets/cache/x.png"]) is True

    def test_wildcard_token_covers_all_shapes(self):
        sec = SecurityManager()
        tok = self._tok(sec, ["*://**"])
        assert sec.covers(tok, ["get://content/**", "*://**",
                                "get://security/tokens/*/@self",
                                "library://content/a/b"]) is True

    def test_missing_permission_not_covered(self):
        sec = SecurityManager()
        tok = self._tok(sec, ["get://content/**"])
        assert sec.covers(tok, ["get://assets/**"]) is False
        assert sec.covers(tok, ["get://content/**", "get://assets/**"]) is False

    def test_narrower_token_covers_narrower_target(self):
        sec = SecurityManager()
        tok = self._tok(sec, ["get://content/a/**"])
        assert sec.covers(tok, ["get://content/a/b/**"]) is True
        assert sec.covers(tok, ["get://content/**"]) is False

    def test_single_star_does_not_cover_double_star(self):
        sec = SecurityManager()
        tok = self._tok(sec, ["get://content/*"])
        assert sec.covers(tok, ["get://content/*"]) is True
        assert sec.covers(tok, ["get://content/**"]) is False

    def test_literal_does_not_cover_pattern(self):
        sec = SecurityManager()
        tok = self._tok(sec, ["get://content/a"])
        assert sec.covers(tok, ["get://content/a"]) is True
        assert sec.covers(tok, ["get://content/*"]) is False

    def test_negation_blocks_coverage(self):
        sec = SecurityManager()
        tok = self._tok(sec, ["get://content/**", "!get://content/secret/**"])
        assert sec.covers(tok, ["get://content/**"]) is False       # 有缺口
        assert sec.covers(tok, ["get://content/other/**"]) is True  # 不相交
        assert sec.covers(tok, ["!get://content/secret/**"]) is True
        assert sec.covers(tok, ["!get://content/x/**"]) is False    # 否定不够广

    def test_no_token_or_empty(self):
        sec = SecurityManager()
        tok = self._tok(sec, ["get://content/**"])
        assert sec.covers(None, ["get://content/**"]) is False
        assert sec.covers(TokenStr.of("runtime:app/nope"),
                          ["get://content/**"]) is False
        assert sec.covers(tok, []) is False


class TestDerive:
    def _parent(self, sec):
        return _mint(sec, ["get://assets/**", "json://assets/sources/ns:s/**"])

    def test_subset_allowed(self):
        sec = SecurityManager()
        parent = self._parent(sec)
        child = sec.derive(parent, ["json://assets/sources/ns:s/**"],
                           kind=TokenKind.PERSISTENT, prefix="sources/ns:s")
        assert sec.check(child, "json://assets/sources/ns:s/c.json") is None
        # 子 token 不能越出自己申请的范围
        d = sec.check(child, "get://assets/cache/x.png")
        assert d is not None

    def test_subset_violation_raises(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"])
        with pytest.raises(ValueError, match="超出父"):
            sec.derive(parent, ["open://assets/**"],
                       kind=TokenKind.EPHEMERAL, prefix="app", ttl=10)

    def test_derive_from_unknown_parent_raises(self):
        sec = SecurityManager()
        unknown = TokenStr.of("runtime:app/nope")       # 形态合法但未登记
        with pytest.raises(ValueError, match="父 token"):
            sec.derive(unknown, ["get://assets/**"],
                       kind=TokenKind.EPHEMERAL, prefix="app", ttl=10)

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
                       kind=TokenKind.EPHEMERAL, prefix="app", ttl=3600)

    def test_child_parent_digest_recorded(self):
        sec = SecurityManager()
        parent = self._parent(sec)
        child = sec.derive(parent, ["get://assets/**"],
                           kind=TokenKind.PERSISTENT, prefix="sources/ns:s")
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


class TestRevokeZone:
    """``revoke(target)``：先按 token 解析，解析不到再按**完整前缀**退区。

    - 已登记的 token（含 ``@self`` 传自身）→ 只撤这一枚，**不**连带同区；
    - 其它文本 → 当作 prefix（完整匹配，不做通配）退掉该区全部 token；
    - ``None`` / 其它类型 → ``TypeError``（撤销必须有明确目标）。
    """

    def _three(self, sec, **kw):
        root = _root(sec)
        t1 = sec.derive(root, ["get://content/**"],
                        kind=TokenKind.PERSISTENT, prefix="browse", **kw)
        t2 = sec.derive(root, ["get://content/**"],
                        kind=TokenKind.PERSISTENT, prefix="browse", **kw)
        other = sec.derive(root, ["get://content/**"],
                           kind=TokenKind.PERSISTENT, prefix="other", **kw)
        return t1, t2, other

    def test_token_revoke_only_that_one(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        t1, t2, other = self._three(sec)
        assert sec.revoke(t1) is True                  # 传自身（已登记）
        assert sec.lookup(t1) is None
        assert sec.check(t2, "get://content/a") is None       # 同区兄弟不受影响
        assert sec.check(other, "get://content/a") is None
        raw = path.read_text(encoding="utf-8")
        assert str(t1.digest()) not in raw
        assert str(t2.digest()) in raw

    def test_token_text_revoke_only_that_one(self):
        """文本形态（cookie）同样按 token 解析 → 只撤这一枚。"""
        sec = SecurityManager()
        t1, t2, _ = self._three(sec)
        assert sec.revoke(str(t1)) is True
        assert sec.lookup(t1) is None
        assert sec.check(t2, "get://content/a") is None

    def test_prefix_revoke_drops_whole_zone(self, tmp_path):
        """解析不成已登记 token → 按**完整前缀**退区（显式操作）。"""
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        t1, t2, other = self._three(sec)
        assert sec.revoke("browse") is True
        for t in (t1, t2):
            assert sec.lookup(t) is None
            assert sec.check(t, "get://content/a") is not None
        assert sec.check(other, "get://content/a") is None    # 别的区不受影响
        raw = path.read_text(encoding="utf-8")
        assert str(t1.digest()) not in raw
        assert str(t2.digest()) not in raw
        assert str(other.digest()) in raw

    def test_prefix_is_exact_not_glob(self):
        """完整前缀：``browse`` 不匹配 ``browse2``，也不匹配 ``brows``。"""
        sec = SecurityManager()
        root = _root(sec)
        t = sec.derive(root, ["get://content/**"],
                       kind=TokenKind.PERSISTENT, prefix="browse2")
        assert sec.revoke("browse") is False
        assert sec.check(t, "get://content/a") is None
        assert sec.revoke("browse2") is True
        assert sec.check(t, "get://content/a") is not None

    def test_prefix_with_no_tokens_is_false(self):
        sec = SecurityManager()
        assert sec.revoke("no/such/zone") is False

    def test_unknown_token_text_falls_back_to_prefix(self):
        """形态像 token 但未登记 → 退化成按整串当 prefix（无匹配 → False）。"""
        sec = SecurityManager()
        self._three(sec)
        assert sec.revoke("persistent:browse/not-a-real-token") is False

    def test_none_and_bad_type_rejected(self):
        sec = SecurityManager()
        with pytest.raises(TypeError):
            sec.revoke(None) # pyright: ignore[reportArgumentType] # 期待报错
        with pytest.raises(TypeError):
            sec.revoke(123) # pyright: ignore[reportArgumentType] # 期待报错


class TestRevokeLookup:
    def test_revoke_then_check_denies(self):
        sec = SecurityManager()
        tok = _mint(sec, DEFAULT_PERMISSIONS)
        assert sec.revoke(tok) is True
        d = sec.check(tok, "get://assets/cache/x.png")
        assert d is not None
        assert sec.revoke(tok) is False
        # 形态非法 / 未登记的文本 → 按前缀退区，没匹配到就是"没吊销到东西"
        assert sec.revoke("junk") is False
        # 撤销必须有明确目标：None / 非 TokenLike|str 一律 TypeError
        with pytest.raises(TypeError):
            sec.revoke(cast(Any, None))

    def test_lookup_metadata(self):
        sec = SecurityManager()
        tok = _mint(sec, DEFAULT_PERMISSIONS, note="library")
        info = sec.lookup(TokenStr.of(str(tok)))   # 文本形态（cookie）也能查
        assert info is not None
        assert info.note == "library"
        assert "get://assets/**" in info.permissions
        assert info.prefix == "app"

    def test_lookup_unknown(self):
        assert SecurityManager().lookup(None) is None
        assert SecurityManager().lookup(TokenStr.of("runtime:app/none")) is None
        assert SecurityManager().lookup(TokenStr.of("junk")) is None


class TestPersist:
    def test_persistent_survives_restart(self, tmp_path):
        path = tmp_path / "security" / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _mint(sec, DEFAULT_PERMISSIONS, kind=TokenKind.PERSISTENT,
                    prefix="browse", note="cookie")
        assert path.is_file()
        # 新进程（新 manager，同一路径）认得旧 token
        sec2 = SecurityManager(persist_path=path)
        assert sec2.check(tok, "get://assets/cache/x.png") is None
        # 落盘只存 TokenDigest（不回写明文）
        raw = path.read_text(encoding="utf-8")
        assert str(tok.digest()) in raw
        assert str(tok) not in raw

    def test_runtime_not_persisted(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        _root(sec)                                   # ROOT 也不落盘
        _mint(sec, DEFAULT_PERMISSIONS)                 # runtime 默认
        _mint(sec, ["get://assets/**"], kind=TokenKind.EPHEMERAL, ttl=60)
        assert not path.exists()

    def test_revoke_persists(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _mint(sec, DEFAULT_PERMISSIONS, kind=TokenKind.PERSISTENT)
        sec.revoke(tok)
        sec2 = SecurityManager(persist_path=path)
        d = sec2.check(tok, "get://assets/cache/x.png")
        assert d is not None

    def test_expired_records_pruned_on_load(self, tmp_path):
        """重启即清掉过期记录：文件里不该留死条目（看起来像"还有效"）。"""
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = sec.derive(_root(sec), ["get://content/**"],
                         kind=TokenKind.PERSISTENT, prefix="browse", ttl=0.01)
        assert str(tok.digest()) in path.read_text(encoding="utf-8")
        time.sleep(0.05)
        sec2 = SecurityManager(persist_path=path)          # 重启
        assert sec2.lookup(tok) is None
        assert str(tok.digest()) not in path.read_text(encoding="utf-8")

    def test_no_path_is_in_memory(self, tmp_path):
        sec = SecurityManager()                     # persist_path=None
        tok = _mint(sec, DEFAULT_PERMISSIONS, kind=TokenKind.PERSISTENT)
        assert sec.check(tok, "get://assets/cache/x.png") is None
        assert not (tmp_path / "anything").exists()


class TestDefaultPermissionsContract:
    def test_no_security_permission_by_default(self):
        """派生 / 查询 / 吊销是显式授予的能力，默认 token 一律没有。"""
        assert not any(p.startswith("get://security/") for p in
                       DEFAULT_PERMISSIONS)

    def test_write_paths_not_in_default(self):
        assert not any(p.startswith(("open://", "json://", "read://"))
                       for p in DEFAULT_PERMISSIONS)

    def test_default_permissions_are_explicit_globs(self):
        """默认权限一律显式通配符（``path/**``）——没有隐式目录语义。"""
        assert all(("*" in p or "?" in p) for p in DEFAULT_PERMISSIONS)
        assert any(p.endswith("/**") for p in DEFAULT_PERMISSIONS)
        assert any(("*" in p or "?" in p) for p in ROOT_PERMISSIONS)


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
                       kind=TokenKind.EPHEMERAL, prefix="app")

    def test_real_subset_still_allowed(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://content/*"], kind=TokenKind.EPHEMERAL)
        child = sec.derive(parent, ["get://content/x"],
                           kind=TokenKind.EPHEMERAL, prefix="app")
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
                           kind=TokenKind.EPHEMERAL, prefix="app")
        p_info = sec.lookup(parent)
        c_info = sec.lookup(child)
        assert p_info is not None and c_info is not None
        assert c_info.expires_at > 0            # 派生不得把「不过期」放大给子
        assert c_info.expires_at <= p_info.expires_at + 1e-3

    def test_ttl_none_of_eternal_parent_stays_eternal(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"], kind=TokenKind.RUNTIME)
        child = sec.derive(parent, ["get://assets/**"],
                           kind=TokenKind.RUNTIME, prefix="app")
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


class TestCoversTrailingDoubleStar:
    def test_double_star_does_not_cover_bare_prefix(self):
        sec = SecurityManager()
        tok = _mint(sec, ["get://assets/**"], kind=TokenKind.RUNTIME)
        assert sec.covers(tok, ["get://assets"]) is False
        assert sec.covers(tok, ["get://assets/**"]) is True
        assert sec.covers(tok, ["get://assets/x"]) is True


class TestPersistAtomic:
    def test_no_tmp_residue_and_valid_content(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _mint(sec, ["get://assets/**"], kind=TokenKind.PERSISTENT,
                    prefix="browse")
        assert str(tok.digest()) in path.read_text(encoding="utf-8")
        assert list(tmp_path.glob("*.tmp")) == []      # 不留临时文件


# --------------------------------------------------------------------------- #
# token 续期：策略边界 / 父级收敛 / 过期清理
# --------------------------------------------------------------------------- #

def _renewable(sec: SecurityManager, ttl: float = 60.0,
               max_duration: float = 600.0,
               max_expires_at: float = 0.0, prefix: str = "browse") -> Token:
    """派生一个可续期的 persistent token（续期用例的公共起点）。"""
    return sec.derive(_root(sec), DEFAULT_PERMISSIONS,
                      kind=TokenKind.PERSISTENT, prefix=prefix, ttl=ttl,
                      renew=RenewPolicy(allowed=True, max_duration=max_duration,
                                        max_expires_at=max_expires_at))


class TestRenew:
    """只有带策略的 token 能续；新过期时间单调不减且被绝对上限封顶。"""

    def test_default_policy_is_not_renewable(self):
        sec = SecurityManager()
        tok = _mint(sec, DEFAULT_PERMISSIONS, kind=TokenKind.PERSISTENT,
                    prefix="browse", ttl=60)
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
                    prefix="browse", ttl=60)               # 未授予续期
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
                       prefix="app",
                       renew=RenewPolicy(allowed=True, max_duration=10,
                                         max_expires_at=time.time() + 1000))

    def test_unbounded_counts_as_beyond(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       ttl=100)
        with pytest.raises(ValueError, match="续期上限不得晚于父 token"):
            sec.derive(parent, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       prefix="app",
                       renew=RenewPolicy(allowed=True, max_duration=10))

    def test_within_parent_allowed(self):
        sec = SecurityManager()
        parent = _mint(sec, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                       ttl=100)
        child = sec.derive(parent, ["get://assets/**"],
                           kind=TokenKind.EPHEMERAL, prefix="app",
                           renew=RenewPolicy(allowed=True, max_duration=10,
                                             max_expires_at=time.time() + 50))
        info = sec.lookup(child)
        assert info is not None and info.renew.allowed is True

    def test_eternal_parent_accepts_unbounded(self):
        sec = SecurityManager()
        child = sec.derive(_root(sec), ["get://assets/**"],
                           kind=TokenKind.PERSISTENT, prefix="browse",
                           renew=RenewPolicy(allowed=True, max_duration=60))
        info = sec.lookup(child)
        assert info is not None and info.renew.max_expires_at == 0.0


class TestExpiredCleanup:
    """过期清理只在启动时统一做一次；运行期查 / 鉴权只摘内存。"""

    def test_lookup_drops_memory_without_writing(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = sec.derive(_root(sec), ["get://content/**"],
                         kind=TokenKind.PERSISTENT, prefix="browse", ttl=0.01)
        stamped = path.read_text(encoding="utf-8")
        time.sleep(0.05)

        assert sec.lookup(tok) is None
        assert path.read_text(encoding="utf-8") == stamped   # 未因此写盘

    def test_check_drops_memory_without_writing(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = sec.derive(_root(sec), ["get://content/**"],
                         kind=TokenKind.PERSISTENT, prefix="browse", ttl=0.01)
        stamped = path.read_text(encoding="utf-8")
        time.sleep(0.05)

        denial = sec.check(tok, "get://content/x")
        assert denial is not None and denial.code == ERROR_CODE_UNAUTHORIZED
        assert path.read_text(encoding="utf-8") == stamped

    def test_purge_counts_and_keeps_valid(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        dead = sec.derive(_root(sec), ["get://content/**"],
                          kind=TokenKind.PERSISTENT, prefix="dead", ttl=0.01)
        alive = sec.derive(_root(sec), ["get://content/**"],
                           kind=TokenKind.PERSISTENT, prefix="live", ttl=600)
        time.sleep(0.05)

        assert sec.purge_expired() == 1
        assert sec.lookup(alive) is not None
        assert str(dead.digest()) not in path.read_text(encoding="utf-8")

    def test_persist_drops_expired_entries(self, tmp_path):
        """落盘不把已过期条目写回文件（哪怕内存里还留着）。"""
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        dead = sec.derive(_root(sec), ["get://content/**"],
                          kind=TokenKind.PERSISTENT, prefix="dead", ttl=0.01)
        time.sleep(0.05)
        live = sec.derive(_root(sec), ["get://content/**"],
                          kind=TokenKind.PERSISTENT, prefix="live", ttl=600)

        raw = path.read_text(encoding="utf-8")
        assert str(live.digest()) in raw
        assert str(dead.digest()) not in raw

    def test_legacy_file_without_renew_is_not_renewable(self, tmp_path):
        """旧盘没有 renew 键 → 读回即"不可续期"，且不影响启动。"""
        import json

        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _renewable(sec)
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data:
            item.pop("renew", None)
        path.write_text(json.dumps(data), encoding="utf-8")

        sec2 = SecurityManager(persist_path=path)
        got = sec2.lookup(tok)
        assert got is not None and got.renew == RenewPolicy()
        assert sec2.renew(tok) is None

    def test_negative_renew_values_are_clamped(self, tmp_path):
        import json

        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _renewable(sec)
        data = json.loads(path.read_text(encoding="utf-8"))
        data[0]["renew"] = {"allowed": True, "max_duration": -5,
                            "max_expires_at": -1}
        path.write_text(json.dumps(data), encoding="utf-8")

        sec2 = SecurityManager(persist_path=path)          # 不炸
        got = sec2.lookup(tok)
        assert got is not None
        assert got.renew.allowed is True
        assert got.renew.max_duration == 0.0               # 夹紧到 0
        assert got.renew.max_expires_at == 0.0
        assert sec2.renew(tok) is None                     # 单次时长为 0 → 不续

    def test_junk_renew_field_falls_back_to_default(self, tmp_path):
        import json

        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _renewable(sec)
        data = json.loads(path.read_text(encoding="utf-8"))
        data[0]["renew"] = "junk"                          # 类型不符
        path.write_text(json.dumps(data), encoding="utf-8")

        sec2 = SecurityManager(persist_path=path)
        got = sec2.lookup(tok)
        assert got is not None and got.renew == RenewPolicy()
        assert sec2.renew(tok) is None
