# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""SecurityManager 撤销与过期清理。"""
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




class TestRevokeZone:
    """``revoke(name)``：按**名字区**撤销（该名及其全部后代）。

    - 叶子 token 撤自己的名字 = 撤它这一枚；
    - 有后代时连带撤掉（不允许留下可用的子）；
    - 名字精确匹配，不做通配（``browse`` 不匹配 ``browse2``）；
    - 空名 / 非 str 不接受（撤销必须有明确目标；空名会匹配全部）。
    """

    def _three(self, sec, **kw):
        root = _root(sec)
        t1 = sec.derive(root, ["get://content/**"],
                        kind=TokenKind.PERSISTENT, name="browse/1", **kw)
        t2 = sec.derive(root, ["get://content/**"],
                        kind=TokenKind.PERSISTENT, name="browse/2", **kw)
        other = sec.derive(root, ["get://content/**"],
                           kind=TokenKind.PERSISTENT, name="other/1", **kw)
        return t1, t2, other

    def test_leaf_revoke_only_that_one(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        t1, t2, other = self._three(sec)
        info = sec.lookup(t1)
        assert info is not None
        assert sec.revoke(info.name) is True
        assert sec.lookup(t1) is None
        assert sec.check(t2, "get://content/a") is None       # 同区兄弟不受影响
        assert sec.check(other, "get://content/a") is None
        raw = path.read_text(encoding="utf-8")
        assert str(t1.digest()) not in raw
        assert str(t2.digest()) in raw

    def test_zone_revoke_drops_whole_zone(self, tmp_path):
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

    def test_zone_revoke_drops_descendants(self):
        """撤父名区必须连带撤掉后代，不留可用的子 token。"""
        sec = SecurityManager()
        parent = _mint(sec, ["get://content/**"], name="browse")
        child = sec.derive(parent, ["get://content/**"],
                           kind=TokenKind.RUNTIME, name="child")
        assert sec.revoke("browse") is True
        assert sec.lookup(parent) is None
        assert sec.lookup(child) is None

    def test_name_is_exact_not_glob(self):
        """完整名字：``browse`` 不匹配 ``browse2``。"""
        sec = SecurityManager()
        root = _root(sec)
        t = sec.derive(root, ["get://content/**"],
                       kind=TokenKind.PERSISTENT, name="browse2")
        assert sec.revoke("browse") is False
        assert sec.check(t, "get://content/a") is None
        assert sec.revoke("browse2") is True
        assert sec.check(t, "get://content/a") is not None

    def test_name_with_no_tokens_is_false(self):
        sec = SecurityManager()
        assert sec.revoke("no/such/zone") is False

    def test_empty_name_rejected(self):
        """空名会匹配全部 token（ROOT 名为空），必须显式拒绝。"""
        sec = SecurityManager()
        _mint(sec, ["get://content/**"])
        with pytest.raises(ValueError):
            sec.revoke("")
        with pytest.raises(ValueError):
            sec.revoke(" / ")

    def test_none_and_bad_type_rejected(self):
        sec = SecurityManager()
        with pytest.raises(TypeError):
            sec.revoke(None) # pyright: ignore[reportArgumentType] # 期待报错
        with pytest.raises(TypeError):
            sec.revoke(123) # pyright: ignore[reportArgumentType] # 期待报错



class TestRevokeLookup:
    def test_revoke_then_check_denies(self):
        sec = SecurityManager()
        tok = _mint(sec, DEFAULT_PERMISSIONS, name="app")
        assert sec.revoke("app") is True
        d = sec.check(tok, "get://assets/cache/x.png")
        assert d is not None
        assert sec.revoke("app") is False
        # 没有匹配的名字区 = 没吊销到东西
        assert sec.revoke("junk") is False
        # 撤销必须有明确目标：None / 非 str 一律 TypeError
        with pytest.raises(TypeError):
            sec.revoke(cast(Any, None))

    def test_lookup_metadata(self):
        sec = SecurityManager()
        tok = _mint(sec, DEFAULT_PERMISSIONS, name="app", note="library")
        info = sec.lookup(TokenStr.of(str(tok)))   # 文本形态（cookie）也能查
        assert info is not None
        assert info.note == "library"
        assert "get://assets/**" in info.permissions
        assert info.name == "app"

    def test_lookup_unknown(self):
        assert SecurityManager().lookup(None) is None
        assert SecurityManager().lookup(TokenStr.of("runtime:app:none")) is None
        assert SecurityManager().lookup(TokenStr.of("junk")) is None



class TestExpiredCleanup:
    """过期清理只在启动时统一做一次；运行期查 / 鉴权只摘内存。"""

    def test_lookup_drops_memory_without_writing(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = sec.derive(_root(sec), ["get://content/**"],
                         kind=TokenKind.PERSISTENT, name="browse", ttl=0.01)
        stamped = path.read_text(encoding="utf-8")
        time.sleep(0.05)

        assert sec.lookup(tok) is None
        assert path.read_text(encoding="utf-8") == stamped   # 未因此写盘

    def test_check_drops_memory_without_writing(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = sec.derive(_root(sec), ["get://content/**"],
                         kind=TokenKind.PERSISTENT, name="browse", ttl=0.01)
        stamped = path.read_text(encoding="utf-8")
        time.sleep(0.05)

        denial = sec.check(tok, "get://content/x")
        assert denial is not None and denial.code == ERROR_CODE_UNAUTHORIZED
        assert path.read_text(encoding="utf-8") == stamped

    def test_purge_counts_and_keeps_valid(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        # 先签发长命 token：derive 会顺手摘掉已过期条目，dead 先签发可能在
        # purge 前就被摘走，令计数为 0。
        alive = sec.derive(_root(sec), ["get://content/**"],
                           kind=TokenKind.PERSISTENT, name="live", ttl=600)
        dead = sec.derive(_root(sec), ["get://content/**"],
                          kind=TokenKind.PERSISTENT, name="dead", ttl=0.01)
        time.sleep(0.05)

        assert sec.purge_expired() == 1
        assert sec.lookup(alive) is not None
        assert str(dead.digest()) not in path.read_text(encoding="utf-8")

    def test_persist_drops_expired_entries(self, tmp_path):
        """落盘不把已过期条目写回文件（哪怕内存里还留着）。"""
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        dead = sec.derive(_root(sec), ["get://content/**"],
                          kind=TokenKind.PERSISTENT, name="dead", ttl=0.01)
        time.sleep(0.05)
        live = sec.derive(_root(sec), ["get://content/**"],
                          kind=TokenKind.PERSISTENT, name="live", ttl=600)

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
