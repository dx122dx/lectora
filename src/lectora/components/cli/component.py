# -*- coding: utf-8 -*-
"""CLI 组件的声明：``session.cli`` + 构造参数。

命令执行面在 :mod:`.api`；本模块只负责装配（身份、argv）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional, TypedDict

from lectora.components import security
from lectora.core.session import SessionError, marks, register
from lectora.typecheck import FreeDict

from .api import Cli

if TYPE_CHECKING:
    from lectora.components.security import Token
    from lectora.core.session import Session

#: CLI 的**管理身份**权限：CLI 是进程所有者，要覆盖任意源 / 脚本 / 导出模块
#: 声明的权限，因此能力与 ROOT 等价。
CLI_PERMISSIONS = ("*://**",)


class CliParams(TypedDict, total=False):
    """``CliComponent`` 的构造参数。

    ``argv`` 是剥完保留参数（``-c`` / ``-D``）的 token 流；``tail`` 是首个裸
    ``--`` 之后的逐字尾段（``None`` = 没写分隔符，只有 ``scripts run`` 消费）。
    """

    argv: list[str]
    tail: Optional[list[str]]


@register
@marks.component("cli", "Cli")
@marks.params(CliParams)
@security.acquire_token(CLI_PERMISSIONS)
@marks.stub_import(["from lectora.components.cli import Cli"])
class CliComponent:
    """``session.cli``：命令行执行面的装配点。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: "Token | None" = None) -> None:
        if token is None:
            raise SessionError("cli 组件缺少令牌")
        self.value: Cli = Cli(
            token,
            argv=list(params.get("argv") or []),
            tail=params.get("tail"),
        )


__all__ = ["CLI_PERMISSIONS", "CliComponent", "CliParams"]
