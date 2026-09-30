# -*- coding: utf-8 -*-
"""argparse 的帮助渲染：用 Rich 直接渲染，而不是预渲染成字符串再塞回 epilog。

``RichArgumentParser`` 重写 ``print_help``：usage / description / 选项组 /
子命令 / epilog 全部交给 Rich ``Console``（epilog 仍是 rich markup，原样
``print(markup=True)``）。此前是把 markup 预先渲染成带 ANSI 的字符串交给
argparse 当 epilog 打印，靠手写空格对齐的表格在宽字符 / 长文本下会错位。

颜色探测沿用 isatty + ``NO_COLOR`` + ``TERM≠dumb``；非 TTY 下输出纯文本，
无控制序列。除 ``rich``（已是硬依赖）外不引入新依赖。
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from rich.console import Console
from rich.table import Table
from rich.text import Text

from ..core.console import get_output_console

# argparse 的默认英文标签（命令名 / 选项说明都在各子命令自己的 help 里）。
_USAGE_PREFIX = "usage: "
_GROUP_TITLES = {
    "positional arguments": "位置参数",
    "options": "选项",
    "optional arguments": "选项",       # 3.10 以前的默认标题
}
# argparse 自动补的 -h 说明（其它 help 都由各命令自己给中文）。
_HELP_ACTION_TEXT = {"show this help message and exit": "显示本帮助并退出"}


def _use_color() -> bool:
    """颜色探测：TTY 且未设 ``NO_COLOR`` 且 ``TERM`` 非 dumb。"""
    try:
        is_tty = sys.stdout.isatty()
    except Exception:
        is_tty = False
    return bool(
        is_tty
        and not os.environ.get("NO_COLOR")
        and os.environ.get("TERM", "").lower() != "dumb"
    )


def _make_console(file: Any = None) -> Console:
    """构造帮助专用 Console。

    ``file=None`` 时复用共享 Console 的流（stdout，或已切到 stderr 的日志流）；
    但独立控制颜色与排版，避免受日志 / 进度条 Console 的运行期状态影响；
    ``width=10_000 + soft_wrap`` 保证 epilog 里靠空格对齐的列不被重排。

    ``file`` 取 ``Any``：``print_help`` 的入参是 argparse 的
    ``SupportsWrite[str]``，而 rich 的 ``Console`` 收 ``IO[str]``，两套协议
    对不上，这里只做透传。
    """
    shared = get_output_console()
    color = _use_color()
    return Console(
        file=shared.file if file is None else file,
        force_terminal=color,
        color_system="standard" if color else None,
        no_color=not color,
        highlight=False,
        soft_wrap=True,
        width=10_000,
    )


class RichArgumentParser(argparse.ArgumentParser):
    """用 Rich 渲染 ``-h/--help`` 的 ArgumentParser。

    子命令解析器由 ``add_subparsers()`` 按 ``type(self)`` 自动继承本类，
    因此各级帮助走同一条渲染管线。
    """

    def print_help(self, file: Any = None) -> None:  # noqa: D401 - 重写走 Rich
        self._render_help(_make_console(file))

    # -- 内部渲染 ----------------------------------------------------------- #

    def _render_help(self, console: Console) -> None:
        usage = self.format_usage().strip()
        if usage.startswith(_USAGE_PREFIX):        # argparse 写死英文前缀
            usage = "用法: " + usage[len(_USAGE_PREFIX):]
        if usage:
            console.print(Text(usage, style="bold"))
            console.print()

        if self.description:
            console.print(self.description, markup=True)
            console.print()

        fmt = self._get_formatter()

        for group in self._action_groups:
            actions = list(group._group_actions)
            if not actions:
                continue

            is_cmd = any(
                isinstance(a, argparse._SubParsersAction) for a in actions
            )
            title = "命令" if is_cmd else _GROUP_TITLES.get(
                group.title or "", group.title or "")
            if title:
                console.print(Text(title, style="bold underline"))

            table = Table(
                box=None,
                show_header=False,
                show_edge=False,
                padding=(0, 2),
                expand=False,
            )

            for action in actions:
                if isinstance(action, argparse._SubParsersAction):
                    self._render_subcommands(table, action)
                    continue
                inv = fmt._format_action_invocation(action)
                help_text = (fmt._expand_help(action)
                             if action.help is not None else "")
                table.add_row(Text(inv, style="bold cyan"),
                              Text(_HELP_ACTION_TEXT.get(help_text, help_text)))

            console.print(table)
            console.print()

        if self.epilog:
            console.print(self.epilog, markup=True)

    @staticmethod
    def _render_subcommands(table: Table,
                            action: "argparse._SubParsersAction") -> None:
        """子命令列表（名字 + 说明）。

        说明文字由 ``add_parser(help=...)`` 登记在 argparse 的伪 action 上，
        **不在**子解析器对象上；直接读 ``action.choices[name].help`` 会全部
        拿到空串。
        """
        for sub in getattr(action, "_choices_actions", []):
            table.add_row(Text(sub.metavar or sub.dest, style="bold cyan"),
                          Text(sub.help or ""))


__all__ = ["RichArgumentParser"]
