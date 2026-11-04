# -*- coding: utf-8 -*-
"""CLI 域组件：``session.cli``。

当前只承载入口授予的身份（``component/cli`` 令牌）；命令方法后续加在
:class:`Cli` 上，入口的取值方式（``session.cli.token``）保持不变。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.components import security
from lectora.core import session
from lectora.typecheck import FreeDict

if TYPE_CHECKING:
    from lectora.components.security import Token
    from lectora.core.session import Session

#: CLI 的**管理身份**权限：CLI 是进程所有者，要覆盖任意源 / 脚本 / 导出模块
#: 声明的权限，因此能力与 ROOT 等价。
CLI_PERMISSIONS = ("*://**",)

class Cli:
    """CLI 占位"""

    def __init__(self, token: 'Token') -> None:
        self._token: 'Token' = token

    @property
    def token(self) -> 'Token':
        return self._token


@session.register
@session.marks.component("cli", "Cli")
@security.acquire_token(CLI_PERMISSIONS)
@session.marks.stub_import(["from lectora.components.cli import Cli"])
class CliComponent:
    """CLI 组件占位"""

    def __init__(self, sess: "Session", params: FreeDict,
                 *, token: "Token | None" = None) -> None:
        if token is None:
            raise session.SessionError("cli 组件缺少令牌")
        self.value: Cli = Cli(token)


__all__ = ["Cli", "CliComponent"]
