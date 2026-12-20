# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""security 域 Session 组件声明。"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, TypeVar

from lectora.components.paths.component import PathsComponent
from lectora.core import session
from lectora.core.session import Component
from lectora.typecheck import FreeDict

from .manager import SecurityManager, Token, TokenKind, TokenStr

if TYPE_CHECKING:
    from lectora.core.session import Session

#: Session 私有持有 ROOT token 的属性名（首次装配时写入，cleanup 时删除）。
_ROOT_TOKEN_ATTR = '_SecurityComponent_root_token'

_C = TypeVar("_C", bound=type[Any])


def acquire_token(permissions: Iterable[str]) -> Callable[[_C], _C]:
    """声明组件需要一枚从 ROOT 派生的 ``component/<name>`` 令牌。

    令牌在构造前由 preinit 派生并以 ``token=`` 传入 ``__init__``；``name``
    取组件的声明名（``@marks.component(name)``）。
    用法与普通装饰器一致，必须写在 ``@component`` 之下。
    """
    perms = tuple(permissions)

    def preinit(sess: "Session", kwargs: dict[str, Any],
                ctx: "session.marks.HookContext") -> None:
        sec = sess.get[SecurityComponent]()   # 触发组件装配：ROOT 在此取走
        root = getattr(sess, _ROOT_TOKEN_ATTR)
        if root is None or not isinstance(root, (Token, TokenStr)):
            raise session.SessionError("在 Session 内找不到合法 ROOT Token")
        name = ctx.spec.name or "component"
        kwargs["token"] = sec.derive(
            root, perms, kind=TokenKind.RUNTIME,
            name=f"component/{name}", note=f"internal:component/{name}")

    return session.marks.hook(
        lambda hooks: replace(
            hooks, preinit=tuple(hooks.preinit) + (preinit,)))


@session.marks.component("security")
@session.marks.dependencies(PathsComponent)
class SecurityComponent(Component[SecurityManager]):
    """Session 的 token 管理器（``session.get[SecurityComponent]()``）。

    首次装配时一次性取走 ROOT 并交给 Session 私有持有；本组件不声明
    ``acquire_token`` —— 它是所有派生的根，自己不需要令牌。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        self.session: "Session" = session
        self.value: SecurityManager = SecurityManager(
            persist_path=session.get[PathsComponent]().token_store)
        setattr(session, _ROOT_TOKEN_ATTR, self.value.take_root())

    def cleanup(self) -> None:
        delattr(self.session, _ROOT_TOKEN_ATTR)


__all__ = ["SecurityComponent", "acquire_token", "_ROOT_TOKEN_ATTR"]
