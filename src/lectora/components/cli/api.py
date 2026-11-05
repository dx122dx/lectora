# -*- coding: utf-8 -*-
"""``session.cli``：命令行执行面（同名命令方法 + ``run`` 派发）。

argv 由入口经 :class:`~.component.CliParams` 传入；首次执行命令时才建解析器
并解析 —— 解析器要读配置默认值（browse 的监听地址 / 端口），而配置在
Session 构造期才装配。只为取身份访问 ``session.cli`` 时不解析、不退出。
"""
from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Optional, Sequence

from lectora.core.session import SessionBound

from .errors import fail
from .exit import Exit
from .parser import build_parser

if TYPE_CHECKING:
    from lectora.components.security import TokenLike

    from .help import RichArgumentParser

#: argparse 的 ``dest="cmd"`` 取值；与 :class:`Cli` 的同名方法一一对应。
COMMANDS = (
    "browse", "list", "read", "export", "sources", "contributions",
    "plugins", "scripts", "tokens", "tasks", "help",
)


class Cli(SessionBound):
    """命令行执行面：每个命令一个同名方法，:meth:`run` 按解析结果派发。

    身份是组件装配时从 ROOT 派生的 ``component/cli`` 管理 token，不对外暴露；
    所有命令共用它（命令本身不选择也不派生身份）。
    """

    def __init__(self, token: "TokenLike", *,
                 argv: Sequence[str] = (),
                 tail: Optional[Sequence[str]] = None) -> None:
        self._token: "TokenLike" = token
        self._argv: list[str] = list(argv)
        self._tail: Optional[list[str]] = (
            list(tail) if tail is not None else None)
        self._parser: Optional["RichArgumentParser"] = None
        self._args: Optional[argparse.Namespace] = None

    # ------------------------------------------------------------------ #
    # 解析 / 派发
    # ------------------------------------------------------------------ #

    def _resolve(self) -> "tuple[RichArgumentParser, argparse.Namespace]":
        """解析 argv 并缓存；用法错误由 parser 自己按退出码 2 终止。"""
        if self._parser is None or self._args is None:
            parser = build_parser(self.session.config)
            args = parser.parse_args(self._argv)
            # 尾段原样保留：argparse 对 ``--`` 的处理不一致，见 scripts 命令。
            args.reserved_tail = self._tail
            self._parser, self._args = parser, args
        return self._parser, self._args

    def run(self) -> None:
        """按已解析的命令名派发到同名方法。"""
        cmd = str(getattr(self._resolve()[1], "cmd", "") or "")
        if cmd not in COMMANDS:
            fail(Exit.USAGE, f"未知命令：{cmd}")
        getattr(self, cmd)()

    # ------------------------------------------------------------------ #
    # 命令
    # ------------------------------------------------------------------ #

    def browse(self) -> None:
        from .commands.browse import cmd_browse
        cmd_browse(self.session, self._token, self._resolve()[1])

    def list(self) -> None:
        from .commands.browse import cmd_list
        cmd_list(self.session, self._token, self._resolve()[1])

    def read(self) -> None:
        from .commands.browse import cmd_read
        cmd_read(self.session, self._token, self._resolve()[1])

    def export(self) -> None:
        from .commands.export import cmd_export
        cmd_export(self.session, self._token, self._resolve()[1])

    def sources(self) -> None:
        from .commands.sources import cmd_sources
        cmd_sources(self.session, self._token, self._resolve()[1])

    def contributions(self) -> None:
        from .commands.contributions import cmd_contributions
        cmd_contributions(self.session, self._token, self._resolve()[1])

    def plugins(self) -> None:
        from .commands.plugins import cmd_plugins
        cmd_plugins(self.session, self._resolve()[1])

    def scripts(self) -> None:
        from .commands.scripts import cmd_scripts
        cmd_scripts(self.session, self._token, self._resolve()[1])

    def tokens(self) -> None:
        from .commands.tokens import cmd_tokens
        cmd_tokens(self.session, self._token, self._resolve()[1])

    def tasks(self) -> None:
        from .commands.tasks import cmd_tasks
        cmd_tasks(self.session, self._resolve()[1])

    def help(self) -> None:
        from .help import print_help_topic
        parser, args = self._resolve()
        print_help_topic(parser, args.topic)


__all__ = ["COMMANDS", "Cli"]
