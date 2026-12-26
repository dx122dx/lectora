# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""解析器工厂与根帮助块。

子命令参数由各命令节点声明（见 :mod:`.node` 与 ``commands/``）；本模块只保留
根帮助（配置覆盖表 / 示例 / 退出码表）与把节点树变成 parser 的入口。
"""
from __future__ import annotations

import argparse
import os
from typing import TYPE_CHECKING, Any, Optional

from rich import box
from rich.console import Group
from rich.table import Table
from rich.text import Text

from lectora.components.config import ALL_FIELDS

from .exit import EXIT_TEXT, Exit
from .help import RichArgumentParser
from .render import HelpSection

if TYPE_CHECKING:
    from lectora.components.config import AppConfig

    from .api import Cli

_CONFIG_INTRO = (
    "语法：[cyan]-cKEY=VALUE[/cyan]"
    "（可出现在子命令之前或之后任意位置）"
)
"""「配置覆盖」表前的引言（rich markup）。"""


def _build_config_table() -> Table:
    """「配置覆盖」键表：KEY、TYPE、DEFAULT、说明。

    宽字符与超长 key 由 RichTable 负责对齐；DEFAULT 超宽省略，
    说明列按终端宽度折行。单元格一律包 ``Text``——描述里含
    ``permission[]`` 这类方括号，避免被当 markup 解析。
    """
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, padding=(0, 1),
                  expand=False)
    table.add_column("KEY", overflow="fold", style="cyan")
    table.add_column("TYPE", no_wrap=True)
    table.add_column("DEFAULT", no_wrap=True, overflow="ellipsis",
                     max_width=18)
    table.add_column("说明", overflow="fold")
    for path, f in ALL_FIELDS:
        key = ".".join(path)
        if isinstance(f.default, list):
            default_repr = os.pathsep.join(str(x) for x in f.default)
        else:
            default_repr = str(f.default)
        table.add_row(Text(key), Text(f.type.label), Text(default_repr),
                      Text(f.description))
    return table


def _build_exit_table() -> Table:
    """退出码表：唯一数据源是同包的 :mod:`.exit`。"""
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, padding=(0, 1),
                  expand=False)
    table.add_column("码", justify="right", style="cyan", no_wrap=True)
    table.add_column("含义", overflow="fold")
    for code in Exit:
        table.add_row(Text(str(int(code))), Text(EXIT_TEXT[code]))
    return table


def _build_epilog() -> str:
    """「配置覆盖」表之后的文本段（rich markup 字符串）。"""
    lines: list[str] = []

    lines += [
        "",
        "[bold cyan]引导键（-D，启动期参数）[/bold cyan]：",
        "  [cyan]-Droot=PATH[/cyan]        项目根目录",
        "  [cyan]-Ddata=PATH[/cyan]        data 目录（含 config.json）",
        "  [cyan]-Dconfig.file=PATH[/cyan] 配置文件（忽略 data/config.json）",
        "  [cyan]-Dconfig.fail-fast=BOOL[/cyan] 配置问题汇总后报错退出",
        "",
        "[bold cyan]命名空间[/bold cyan]：所有标识符"
        "（模块名 / 数据源名 / bundle kind）支持",
        "          [cyan]ns:name[/cyan]；裸名走\"内置优先 + 插件唯一匹配\"。",
        "          例：[cyan]lgqm.halu.lu:lzjluzijie[/cyan]",
        "",
        "[bold cyan]日志[/bold cyan]：",
        "  分模块   [cyan]-clog.level=INFO,content.vfs=DEBUG[/cyan]",
        "  文件     [cyan]-clog.file=logs/debug.log[/cyan]"
        "（同时写全量 DEBUG）",
        "  配置文件 [cyan]-Dconfig.file=FILE[/cyan]"
        "（存在时忽略 data/config.json）",
        "  停用插件 [cyan]-cplugin.enabled=false[/cyan]"
        "（插件代码与贡献都不加载）",
        "  插件配置 [cyan]-cplugin:NS:KEY=VALUE[/cyan]"
        "（本次运行覆盖，不落盘）",
        "",
        "[bold cyan]保留参数与终止符[/bold cyan]：",
        "  上面这些开关（[cyan]-c[/cyan] / [cyan]-D[/cyan]）"
        "在 argparse 之前剥离；",
        "  首个 [cyan]--[/cyan] 之后[bold]不再解析[/bold]，原样交给命令"
        "（参数里要用 -c/-D 时写在这里）。",
        "",
        "[bold cyan]阅读[/bold cyan]：",
        "  [cyan]main.py list[/cyan]"
        "                              [dim]# 根目录[/dim]",
        "  [cyan]main.py list Halu/0004[/cyan]"
        "                    [dim]# 指定目录[/dim]",
        "  [cyan]main.py read Halu/0004/0001[/cyan]"
        "               [dim]# 阅读单章[/dim]",
        "",
        "[bold cyan]数据源[/bold cyan]：",
        "  [cyan]main.py sources list[/cyan]"
        "                    [dim]# 列出全部源[/dim]",
        "  [cyan]main.py sources info[/cyan]"
        "                    [dim]# 全部源详情[/dim]",
        "  [cyan]main.py sources info lzjluzijie[/cyan]"
        "       [dim]# 裸名（内置优先）看详情[/dim]",
        "  [cyan]main.py sources update[/cyan]"
        "         [dim]# 更新 builtin:default 组里到期的源[/dim]",
        "  [cyan]main.py sources update -t=a,b[/cyan]"
        "        [dim]# 标签 a 或 b[/dim]",
        "  [cyan]main.py sources update -t=a -t=b[/cyan]"
        "      [dim]# 同时有 a 与 b[/dim]",
        "  [cyan]main.py sources update --out-of-date[/cyan]"
        "      [dim]# 只更新到期的源[/dim]",
        "  [cyan]main.py sources update -f[/cyan]"
        "              [dim]# 忽略连续失败上限[/dim]",
        "  [cyan]main.py sources update -j 4[/cyan]"
        "             [dim]# 并行度 4[/dim]",
        "  [cyan]main.py sources update sc --override 'sc$max_workers=16'[/cyan]",
        "  [cyan]main.py sources update --override 'lzjluzijie@builtin:get-repo$max_workers=16'[/cyan]",
        "  [dim]（旧名 main.py update 已改名：只提示，不执行）[/dim]",
        "",
        "[bold cyan]导出[/bold cyan]：",
        "  [cyan]main.py export Halu/0004 -f builtin:docx[/cyan]"
        "   [dim]# 整卷[/dim]",
        "  [cyan]main.py export Halu/0004/0001 -f builtin:txt[/cyan]"
        "             [dim]# 单章[/dim]",
        "  [cyan]main.py export Halu/0004/0001-0010 -f builtin:txt[/cyan]"
        "        [dim]# 章节范围[/dim]",
        "  [cyan]main.py export Halu/0004,Halu/0005 -f builtin:epub[/cyan]",
        "  [cyan]main.py export Halu/0004 -f builtin:docx --no-warm-images[/cyan]",
        "  [cyan]main.py export Halu/0004 -f builtin:docx -o out/ --name 我的书[/cyan]",
        "  [cyan]main.py export Halu/0004 -f builtin:docx"
        " --override 'builtin:docx@builtin:docx-render$size_pt=10'[/cyan]",
        "",
        "[bold cyan]服务[/bold cyan]（由 lectora.webview 插件提供）：",
        "  [cyan]main.py browse --open[/cyan]",
        "  [cyan]main.py -cplugin:lectora.webview:host=0.0.0.0"
        " -cplugin:lectora.webview:port=9000 browse[/cyan]",
        "",
        "[bold cyan]诊断[/bold cyan]：",
        "  [cyan]main.py plugins list[/cyan]"
        "                   [dim]# 列出全部插件[/dim]",
        "  [cyan]main.py plugins info NAME[/cyan]"
        "              [dim]# 插件详情[/dim]",
        "  [cyan]main.py plugins check[/cyan]"
        "                  [dim]# 依赖检查（退出码 5 = 有缺失）[/dim]",
        "  [cyan]main.py plugins trust NAME[/cyan]"
        "             [dim]# 信任（写 data/lock/plugin-lock.json）[/dim]",
        "  [cyan]main.py plugins config set NS KEY=VALUE[/cyan]"
        "  [dim]# 写插件配置[/dim]",
        "",
        "[bold cyan]插件脚本[/bold cyan]：",
        "  [cyan]main.py scripts list[/cyan]"
        "                    [dim]# 列出全部脚本[/dim]",
        "  [cyan]main.py scripts info NS:NAME[/cyan]"
        "           [dim]# 脚本详情（用法 / 所需权限）[/dim]",
        "  [cyan]main.py scripts run NS:NAME [args…][/cyan]"
        "   [dim]# 执行；退出码即脚本退出码[/dim]",
        "  [dim]  名称 / 标识 / 描述三件套；名称可省，缺省显示 id[/dim]",
        "  [dim]  脚本参数原样转交；首个[/dim] [cyan]--[/cyan]"
        " [dim]之后不再解析保留参数（-c / -D）[/dim]",
    ]
    return "\n".join(lines)


#: 根帮助的三节：配置覆盖 / 示例与约定 / 退出码。
ROOT_HELP_BLOCKS: tuple[HelpSection, ...] = (
    HelpSection("配置覆盖", "config",
                Group(Text.from_markup(_CONFIG_INTRO),
                      _build_config_table())),
    HelpSection("示例与约定", "examples", _build_epilog()),
    HelpSection("退出码", "exit-codes", _build_exit_table()),
)


def build_parser(config: Optional["AppConfig"] = None, *,
                 root: Optional["Cli"] = None) -> RichArgumentParser:
    """由命令节点树构造解析器；``config`` 只用于默认值（browse 的地址 / 端口）。

    ``root`` 给定时复用运行期那棵树；否则新建一棵无身份树——配置损坏、
    Session 建不起来时据此仍能出帮助。
    """
    from .api import Cli

    parser = RichArgumentParser(
        prog="main.py",
        description="临高启明本地阅读器。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    (root if root is not None else Cli()).build_parser(parser, config)
    return parser


def set_pending_errors(parser: Any, errors: list[str]) -> None:
    """把启动期错误注入根与全部子 parser（含嵌套），供 ``-h`` / 用法错误展示。"""
    parser.pending_errors = list(errors)
    for action in getattr(parser, "_actions", ()):
        choices = getattr(action, "choices", None)
        if isinstance(choices, dict):
            for child in choices.values():
                set_pending_errors(child, errors)


__all__ = ["ROOT_HELP_BLOCKS", "build_parser", "set_pending_errors"]
