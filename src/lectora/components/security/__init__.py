# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Token 管理：四类凭证 + gitignore 风格通配符匹配（permissions）+ fail-closed。

公开 API 是安全管理实现本身；Session 组件声明在
:mod:`lectora.components.security.component`，本包入口不导入它。
"""
from __future__ import annotations

from .manager import (DEFAULT_PERMISSIONS, Denial, RenewPolicy, ROOT_PERMISSIONS,
                      SecurityManager, Token, TokenDigest, TokenInfo, TokenKind,
                      TokenLike, TokenStr)

__all__ = [
    "TokenKind", "Token", "TokenStr", "TokenDigest", "TokenLike",
    "TokenInfo", "RenewPolicy", "Denial",
    "DEFAULT_PERMISSIONS", "ROOT_PERMISSIONS", "SecurityManager",
]
