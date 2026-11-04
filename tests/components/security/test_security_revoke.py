# -*- coding: utf-8 -*-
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
