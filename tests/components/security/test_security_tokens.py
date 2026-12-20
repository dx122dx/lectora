# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""SecurityManager token 契约：形态 / fail-closed / ROOT / 权限匹配。"""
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




class TestTokenTypes:
    """Token / TokenStr / TokenDigest 三种形态的职责与互转。"""

    def test_str_round_trips_via_token_str(self):
        tok = _mint(SecurityManager(), ["get://assets/**"],
                    name="sources/ns:src")
        s = str(tok)
        assert isinstance(s, str)
        back = TokenStr(s)                      # 构造即校验
        assert back.name == "sources/ns:src"
        assert back.data == tok.data
        assert back.kind is TokenKind.RUNTIME
        assert str(back) == s

    def test_name_may_contain_slash_and_colon(self):
        tok = _mint(SecurityManager(), ["get://assets/**"],
                    name="sources/lgqm.halu.lu:lzjluzijie")
        parsed = TokenStr(str(tok))
        assert parsed.name == "sources/lgqm.halu.lu:lzjluzijie"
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
        assert d == Token(name=tok.name, data=tok.data,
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
        assert TokenStr.of("bogus:app:x") is None       # 未知 kind
        assert TokenStr.of("runtime::x") is None        # 非 ROOT 名不得为空

    def test_token_digest_of_takes_token_like_only(self):
        tok = _mint(SecurityManager(), ["get://assets/**"])
        assert TokenDigest.of(tok) == tok.digest()
        assert TokenDigest.of(TokenStr(str(tok))) == tok.digest()
        # 裸 str 不是 TokenLike：拒绝（不做"直接 hash 裸串"）
        with pytest.raises(TypeError):
            TokenDigest.of("junk")          # type: ignore[arg-type]
        assert isinstance(tok.digest(), TokenDigest)

    def test_bad_name_rejected(self):
        sec = SecurityManager()
        root = _root(sec)
        for bad in ("", "/x", "../escape", "a//b", "a b", "a?b"):
            with pytest.raises(ValueError):
                sec.derive(root, ["get://assets/**"], name=bad)

    def test_name_uses_shared_url_safe_charset(self):
        """token 名与 Identifier 共用同一字符表（``@`` / ``~`` 合法）。"""
        sec = SecurityManager()
        tok = sec.derive(_root(sec), ["get://assets/**"], name="a@b~c")
        info = sec.lookup(tok)
        assert info is not None and info.name == "a@b~c"

    def test_auto_name_and_kind(self):
        tok = _mint(SecurityManager(), ["get://assets/**"])
        assert tok.name
        assert tok.kind is TokenKind.RUNTIME



class TestTokenName:
    """限定名：唯一、以父名为段前缀、ROOT 为空。"""

    def test_text_format_is_kind_name_data(self):
        sec = SecurityManager()
        root = sec.take_root()
        kind, name, data = str(root).split(":", 2)
        assert kind == "root" and name == "" and data      # root::<data>
        tok = sec.derive(root, ["get://assets/**"], name="component/cli")
        kind, name, data = str(tok).split(":", 2)
        assert kind == "runtime" and name == "component/cli" and data

    def test_child_name_contains_parent_name_as_segment_prefix(self):
        sec = SecurityManager()
        root = sec.take_root()
        parent = sec.derive(root, ["get://assets/**"], name="component/cli")
        child = sec.derive(parent, ["get://assets/**"], name="tokens/list")
        info = sec.lookup(child)
        assert info is not None
        assert info.name == "component/cli/tokens/list"

    def test_auto_name_appends_random_segment(self):
        sec = SecurityManager()
        root = sec.take_root()
        parent = sec.derive(root, ["get://assets/**"], name="component/cli")
        a = sec.lookup(sec.derive(parent, ["get://assets/**"]))
        b = sec.lookup(sec.derive(parent, ["get://assets/**"]))
        assert a is not None and b is not None
        for info in (a, b):
            assert info.name.startswith("component/cli/")
            assert len(info.name) > len("component/cli/")
        assert a.name != b.name

    def test_duplicate_name_rejected(self):
        sec = SecurityManager()
        root = sec.take_root()
        sec.derive(root, ["get://assets/**"], name="component/cli")
        with pytest.raises(ValueError, match="已被占用"):
            sec.derive(root, ["get://assets/**"], name="component/cli")

    def test_revoked_name_can_be_reused(self):
        sec = SecurityManager()
        root = sec.take_root()
        sec.derive(root, ["get://assets/**"], name="app")
        assert sec.revoke("app") is True
        again = sec.derive(root, ["get://assets/**"], name="app")
        assert sec.lookup(again) is not None

    def test_expired_name_can_be_reused(self):
        sec = SecurityManager()
        root = sec.take_root()
        sec.derive(root, ["get://assets/**"], kind=TokenKind.EPHEMERAL,
                   name="app", ttl=0.01)
        time.sleep(0.05)
        again = sec.derive(root, ["get://assets/**"], name="app")
        assert sec.lookup(again) is not None


class TestFailClosed:
    def test_no_token_denies(self):
        sec = SecurityManager()
        d = sec.check(None, "get://assets/cache/x.png")
        assert d is not None and d.code == ERROR_CODE_UNAUTHENTICATED

    def test_unknown_token_denies(self):
        sec = SecurityManager()
        _mint(sec, DEFAULT_PERMISSIONS)
        unknown = TokenStr.of("runtime:app:bogus")      # 形态合法但未登记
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
        assert root.name == ""
        assert str(root).startswith("root::")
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
                         kind=TokenKind.EPHEMERAL, name="sources/ns:s",
                         ttl=60)
        assert sec.check(tok, "open://assets/sources/ns:s/x.json") is None

    def test_root_kind_cannot_be_derived(self):
        """没有"再造一枚 root"的途径：kind=root 不可派生。"""
        sec = SecurityManager()
        root = _root(sec)
        with pytest.raises(ValueError, match="root"):
            sec.derive(root, ["get://assets/**"], kind=TokenKind.ROOT,
                       name="root2")
        # 从 ROOT 派生普通 token 照常
        tok = sec.derive(root, ["get://assets/**"])
        assert sec.check(tok, "get://assets/cache/x.png") is None

    def test_derived_token_scope_is_exactly_what_it_asked(self):
        """子 token 的授权范围 = 点名的那几种，不随父的通配符变大。"""
        sec = SecurityManager()
        root = _root(sec)
        tok = sec.derive(root, ["get://assets/cache/**"], name="cache-only")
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
        child = sec.derive(parent, ["get://content/**"], name="child")
        assert sec.check(child, "get://content/a") is None
        assert sec.check(child, "get://content/secret/x") is not None

    def test_negation_always_allowed_in_derive(self):
        """否定项只收紧权限 → 派生时不需要父授予。"""
        sec = SecurityManager()
        parent = _mint(sec, ["get://content/**"])
        child = sec.derive(parent, ["get://content/**", "!get://content/x/**"],
                           name="child")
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
        return _mint(sec, perms, name="cov")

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
        assert sec.covers(TokenStr.of("runtime:app:nope"),
                          ["get://content/**"]) is False
        assert sec.covers(tok, []) is False



class TestCoversTrailingDoubleStar:
    def test_double_star_does_not_cover_bare_prefix(self):
        sec = SecurityManager()
        tok = _mint(sec, ["get://assets/**"], kind=TokenKind.RUNTIME)
        assert sec.covers(tok, ["get://assets"]) is False
        assert sec.covers(tok, ["get://assets/**"]) is True
        assert sec.covers(tok, ["get://assets/x"]) is True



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
