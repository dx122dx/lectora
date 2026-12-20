# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Session 子包：进程级唯一入口（显式注册 + 惰性构造 + LIFO 收尾）。

- :mod:`.marks` — 声明（``Component`` / ``component`` / ``dependencies`` /
  ``hook`` / ``enable_if``）；
- :mod:`.session` — :class:`Session` 实现：``register`` / ``get`` /
  ``get_component`` / ``maybe`` / ``maybe_component`` 均在实例上调用。

公开符号经此包导出，保持 ``from lectora.core.session import Session`` 等导入路径不变。
"""
from __future__ import annotations

from . import marks
from .bound import SessionBound, SessionError
from .marks import Component
from .session import (Session, current, install_session, maybe_current,
                      reset_session, session_scope)

__all__ = [
    "Session", "SessionError", "SessionBound", "Component",
    "install_session", "current", "maybe_current",
    "reset_session", "session_scope", "marks",
]
