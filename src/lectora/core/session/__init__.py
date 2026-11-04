# -*- coding: utf-8 -*-
"""Session 子包：进程级唯一入口（资源表 + 懒加载 + LIFO 收尾）。

- :mod:`.marks` — 声明（``component`` / ``params`` / ``stub_import`` /
  ``hook`` / ``enable_if``）+ 两个 Protocol + :data:`_REGISTRY`；
- :mod:`.session` — :class:`Session` 实现（无代理方法、无继承）与
  ``register``。

公开符号经此包导出，保持 ``from lectora.core.session import Session`` 等导入路径不变。
"""
from __future__ import annotations

from . import marks
from .bound import SessionBound, SessionError
from .session import (Session, current, install, install_session,
                      maybe_current, register, reset_session, session_scope)

__all__ = [
    "Session", "SessionError", "SessionBound",
    "register", "install", "install_session", "current", "maybe_current",
    "reset_session", "session_scope", "marks",
]
