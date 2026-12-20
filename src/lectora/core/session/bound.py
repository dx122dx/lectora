# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""运行期对象持有会话环境的弱引用绑定。

``SessionError`` 与 :class:`SessionBound` 同处定义：``session`` 模块需要
``isinstance(value, SessionBound)``，而本模块又只能用 ``SessionError``，两者
放在一起才能保持单向依赖（本模块运行期不 import ``session``）。
"""
from __future__ import annotations

import weakref
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from .session import Session


class SessionError(RuntimeError):
    """未安装 Session、组件不可用，或绑定已失效。"""


class SessionBound:
    """持有 Session 的弱引用：方法内经 ``self.session.get[...]()`` 取环境。

    弱引用是必须的：``Session._resources`` 持有 value，value 再强引用 Session
    会让资源图在 ``close()`` 之后仍无法回收。

    子类不得把 ``_session_ref`` 再声明一次（会遮蔽基类 slot）；若子类自定义
    ``__slots__``，须自行补 ``"__weakref__"``。
    """

    __slots__ = ("_session_ref",)

    def bind(self, session: "Session") -> None:
        """绑定会话环境（幂等；重复绑定覆盖旧引用）。"""
        self._session_ref = weakref.ref(session)

    @property
    def session(self) -> "Session":
        """绑定的 Session；未绑定或已被回收 → :class:`SessionError`。"""
        ref: Optional["weakref.ref[Session]"] = getattr(
            self, "_session_ref", None)
        session = ref() if ref is not None else None
        if session is None:
            raise SessionError("对象未绑定 Session，或 Session 已回收")
        return session


__all__ = ["SessionBound", "SessionError"]
