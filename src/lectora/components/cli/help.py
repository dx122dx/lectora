# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""argparse 的帮助渲染：用 Rich 直接渲染，而不是预渲染成字符串再塞回 epilog。

``RichArgumentParser`` 重写 ``print_help``：usage / description / 选项组 /
子命令 / epilog 全部交给 Rich ``Console``（epilog 仍是 rich markup，原样
``print(markup=True)``）。交给 argparse 打印则要靠手写空格对齐，宽字符 /
长文本下必然错位。

颜色探测沿用 isatty + ``NO_COLOR`` + ``TERM≠dumb``；非 TTY 下输出纯文本，
无控制序列。除 ``rich``（已是硬依赖）外不引入新依赖。
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
from typing import Any, NoReturn, Optional

from rich.console import Console
from rich.table import Table
from rich.text import Text

from lectora.utils.console import err_console, get_output_console
from .pager import page_text
from .render import HelpSection, print_toc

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


def _make_console(file: Any = None, *, width: Optional[int] = 10_000,
                  soft_wrap: bool = True) -> Console:
    """构造帮助专用 Console。

    ``file=None`` 时复用共享 Console 的流（stdout，或已切到 stderr 的日志流）；
    但独立控制颜色与排版，避免受日志 / 进度条 Console 的运行期状态影响。

    文本段用默认的 ``width=10_000 + soft_wrap``（靠空格对齐的示例列不被重排）；
    表格传 ``width=None``（自动探测终端）加 ``soft_wrap=False``——说明列才会
    按终端宽度折行。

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
        soft_wrap=soft_wrap,
        width=width,
    )


def _localize_argparse(message: str) -> str:
    """把 argparse 的固定英文句型译成中文（保留原始细节）。"""
    msg = (message or "").strip()
    m = re.match(r"the following arguments are required: (.+)", msg)
    if m:
        return f"缺少必填参数：{m.group(1)}"
    m = re.match(r"argument (.+?): invalid choice: (.+?) "
                 r"\(choose from (.+)\)", msg)
    if m:
        return f"参数 {m.group(1)} 取值非法：{m.group(2)}（可选：{m.group(3)}）"
    m = re.match(r"unrecognized arguments: (.+)", msg)
    if m:
        return f"无法识别的参数：{m.group(1)}"
    m = re.match(r"argument (.+?): expected one argument", msg)
    if m:
        return f"参数 {m.group(1)} 缺少取值"
    m = re.match(r"argument (.+?): invalid (int|float) value: (.+)", msg)
    if m:
        kind = "整数" if m.group(2) == "int" else "浮点数"
        return f"参数 {m.group(1)} 取值不是{kind}：{m.group(3)}"
    m = re.match(r"argument (.+?): (.+)", msg)
    if m:
        return f"参数 {m.group(1)}：{m.group(2)}"
    return f"参数错误：{msg}" if msg else "参数错误"


class RichArgumentParser(argparse.ArgumentParser):
    """用 Rich 渲染 ``-h/--help`` 的 ArgumentParser。

    子命令解析器由 ``add_subparsers()`` 按 ``type(self)`` 自动继承本类，
    因此各级帮助走同一条渲染管线。
    """

    help_blocks: list[Any]
    """可选富块：``str``（rich markup 文本）或任意 rich renderable（如 Table）。

    由调用方在构造后设置；``_render_help`` 在 epilog 之后依序渲染：文本走
    ``width=10_000`` 的文本 console，其余 renderable 用真实终端宽度渲染。
    """

    pending_errors: list[str]
    """启动期已存在的错误（配置错误）；``-h`` 与用法错误都要同时显示它们。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.help_blocks = []
        self.pending_errors = []

    def print_help(self, file: Any = None) -> None:  # noqa: D401 - 重写走 Rich
        # 只有 stdout + TTY 才尝试分页；file=True/重定向保持纯文本。
        if file is None:
            buf = io.StringIO()
            self._render_help(
                _make_console(buf, width=10_000, soft_wrap=True), buf)
            text = buf.getvalue()
            if page_text(text):
                return
            sys.stdout.write(text)
            return
        self._render_help(_make_console(file), file)

    def error(self, message: str) -> NoReturn:  # noqa: D401 - 重写走 Rich
        """用法错误：中文 + Rich 用法行，并同时打印已存在的配置错误。"""
        usage = self.format_usage().strip()
        if usage.startswith(_USAGE_PREFIX):
            usage = "用法: " + usage[len(_USAGE_PREFIX):]
        if usage:
            err_console.print(Text(usage, style="bold"))
        for pending in self.pending_errors:
            err_console.print(Text(pending, style="red"))
        err_console.print(Text(_localize_argparse(message), style="red"))
        self.exit(2)

    # -- 内部渲染 ----------------------------------------------------------- #

    def _render_help(self, console: Console, file: Any = None) -> None:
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

        # 富块（可选）：str 按 markup 走文本段 console；其余 renderable
        # （如 Table）用「真实终端宽度」渲染——说明列才会按终端折行。
        sections: list[HelpSection] = []
        for block in getattr(self, "help_blocks", ()) or ():
            if isinstance(block, HelpSection):
                sections.append(block)
                console.print()
                console.print(Text(block.title, style="bold cyan"))
                if isinstance(block.body, str):
                    console.print(block.body, markup=True)
                else:
                    _make_console(file, width=None,
                                  soft_wrap=False).print(block.body)
            elif isinstance(block, str):
                console.print(block, markup=True)
            else:
                _make_console(file, width=None,
                              soft_wrap=False).print(block)

        print_toc(console, sections,
                  hint=lambda s: f"main.py help {s.slug}")

        # 帮助照常可用，但把启动期错误一并说明（不阻塞 -h / help）。
        if self.pending_errors:
            console.print()
            for pending in self.pending_errors:
                console.print(Text(pending, style="yellow"))

    @staticmethod
    def _render_subcommands(table: Table,
                            action: "argparse._SubParsersAction[argparse.ArgumentParser]"
                ) -> None:
        """子命令列表（名字 + 说明）。

        说明文字由 ``add_parser(help=...)`` 登记在 argparse 的伪 action 上，
        **不在**子解析器对象上；直接读 ``action.choices[name].help`` 会全部
        拿到空串。
        """
        for sub in getattr(action, "_choices_actions", []):
            table.add_row(Text(sub.metavar or sub.dest, style="bold cyan"),
                          Text(sub.help or ""))


def _sub_choices(parser: argparse.ArgumentParser
                 ) -> dict[str, argparse.ArgumentParser]:
    for action in getattr(parser, "_actions", ()):
        choices = getattr(action, "choices", None)
        if isinstance(choices, dict):
            return choices
    return {}


def _sections(parser: argparse.ArgumentParser) -> dict[str, HelpSection]:
    out = {s.slug: s for s in getattr(parser, "help_blocks", ())
           if isinstance(s, HelpSection)}
    for child in _sub_choices(parser).values():
        out.update(_sections(child))
    return out


def help_topic_names(parser: argparse.ArgumentParser) -> set[str]:
    """``help <topic>`` 会消费的全部名称：子命令名 + 根/子命令帮助节 slug。"""
    return set(_sub_choices(parser)) | set(_sections(parser))


def print_help_topic(parser: argparse.ArgumentParser,
                     topic: Optional[str]) -> None:
    """``main.py help [topic]``：命令名 → 命令帮助；slug → 根帮助的一节。"""
    if not topic:
        parser.print_help()
        return
    choices = _sub_choices(parser)
    if topic in choices:
        choices[topic].print_help()
        return
    section = _sections(parser).get(topic)
    if section is not None:
        from rich.console import Group
        from .render import emit
        body = [Text(section.title, style="bold cyan"), section.body]
        pending = list(getattr(parser, "pending_errors", ()) or ())
        if pending:
            body.append(Text(""))
            body.extend(Text(p, style="yellow") for p in pending)
        emit(Group(*body))
        return
    err_console.print(Text(f"未知帮助主题：{topic}", style="red"))
    topics = sorted(set(choices) | set(_sections(parser)))
    if topics:
        err_console.print(Text("可用主题：" + "、".join(topics), style="dim"))
    raise SystemExit(2)


__all__ = ["RichArgumentParser", "help_topic_names", "print_help_topic"]
