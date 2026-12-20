# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Security token 测试的共享装置：ROOT 缓存与派生 helper。"""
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




# --------------------------------------------------------------------------- #
# token 续期：策略边界 / 父级收敛 / 过期清理
# --------------------------------------------------------------------------- #

def _renewable(sec: SecurityManager, ttl: float = 60.0,
               max_duration: float = 600.0,
               max_expires_at: float = 0.0, name: str = "browse") -> Token:
    """派生一个可续期的 persistent token（续期用例的公共起点）。"""
    return sec.derive(_root(sec), DEFAULT_PERMISSIONS,
                      kind=TokenKind.PERSISTENT, name=name, ttl=ttl,
                      renew=RenewPolicy(allowed=True, max_duration=max_duration,
                                        max_expires_at=max_expires_at))
