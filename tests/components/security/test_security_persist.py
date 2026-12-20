# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""SecurityManager 持久化：落盘形态与原子写回。"""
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




class TestPersist:
    def test_persistent_survives_restart(self, tmp_path):
        path = tmp_path / "security" / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _mint(sec, DEFAULT_PERMISSIONS, kind=TokenKind.PERSISTENT,
                    name="browse", note="cookie")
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
        tok = _mint(sec, DEFAULT_PERMISSIONS, kind=TokenKind.PERSISTENT,
                    name="app")
        sec.revoke("app")
        sec2 = SecurityManager(persist_path=path)
        d = sec2.check(tok, "get://assets/cache/x.png")
        assert d is not None

    def test_expired_records_pruned_on_load(self, tmp_path):
        """重启即清掉过期记录：文件里不该留死条目（看起来像"还有效"）。"""
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = sec.derive(_root(sec), ["get://content/**"],
                         kind=TokenKind.PERSISTENT, name="browse", ttl=0.01)
        assert str(tok.digest()) in path.read_text(encoding="utf-8")
        time.sleep(0.05)
        sec2 = SecurityManager(persist_path=path)          # 重启
        assert sec2.lookup(tok) is None
        assert str(tok.digest()) not in path.read_text(encoding="utf-8")

    def test_name_collides_across_restart(self, tmp_path):
        """名字唯一性跨重启生效：盘上已有的名字不能再签。"""
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        sec.derive(_root(sec), ["get://content/**"],
                   kind=TokenKind.PERSISTENT, name="browse/1")
        sec2 = SecurityManager(persist_path=path)
        with pytest.raises(ValueError, match="已被占用"):
            sec2.derive(_root(sec2), ["get://content/**"],
                        kind=TokenKind.PERSISTENT, name="browse/1")

    def test_no_path_is_in_memory(self, tmp_path):
        sec = SecurityManager()                     # persist_path=None
        tok = _mint(sec, DEFAULT_PERMISSIONS, kind=TokenKind.PERSISTENT)
        assert sec.check(tok, "get://assets/cache/x.png") is None
        assert not (tmp_path / "anything").exists()



class TestPersistAtomic:
    def test_no_tmp_residue_and_valid_content(self, tmp_path):
        path = tmp_path / "tokens.json"
        sec = SecurityManager(persist_path=path)
        tok = _mint(sec, ["get://assets/**"], kind=TokenKind.PERSISTENT,
                    name="browse")
        assert str(tok.digest()) in path.read_text(encoding="utf-8")
        assert list(tmp_path.glob("*.tmp")) == []      # 不留临时文件
