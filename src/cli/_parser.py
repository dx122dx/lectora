# -*- coding: utf-8 -*-
"""argparse 构建：build_parser + epilog 文本。"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any, Optional

from rich import box
from rich.console import Group
from rich.table import Table
from rich.text import Text

from ..core.config import (ALL_FIELDS, AppConfig, FormatItem,
                           load_formats)
from ..content.text import validate_encoding
from ._exit import EXIT_TEXT, Exit
from ._help import RichArgumentParser
from ._overrides import _override_type
from ._render import HelpSection
from .commands.browse import cmd_browse, cmd_list, cmd_read
from .commands.contributions import cmd_contributions
from .commands.export import cmd_export
from .commands.plugins import cmd_plugins
from .commands.scripts import cmd_scripts
from .commands.tasks import cmd_tasks
from .commands.tokens import cmd_tokens
from .commands.sources import cmd_sources

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

#: 顶层旧命令名：处理是「提示改名 + 退出 2、不执行」，由 ``cli/_main.py``
#: 在 argparse 之前按首个位置参数拦下。
LEGACY_SOURCES_CMD = "update"


def _encoding(value: str) -> str:
    """``--encoding`` 取值：任意 Python 编解码名（不认识 → argparse 报错）。"""
    try:
        return validate_encoding(value)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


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
    """退出码表：唯一数据源是 ``cli/_exit.py``。"""
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, padding=(0, 1),
                  expand=False)
    table.add_column("码", justify="right", style="cyan", no_wrap=True)
    table.add_column("含义", overflow="fold")
    for code in Exit:
        table.add_row(Text(str(int(code))), Text(EXIT_TEXT[code]))
    return table


def _build_format_table(rows: list[FormatItem]) -> Table:
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, padding=(0, 1),
                  expand=False)
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("名称", no_wrap=True)
    table.add_column("说明", overflow="fold")
    for row in rows:
        table.add_row(Text(str(row.get("id") or "")),
                      Text(str(row.get("name") or "")),
                      Text(str(row.get("description") or "")))
    return table


def _build_epilog() -> str:
    """「配置覆盖」表之后的文本段（rich markup 字符串）。"""
    lines: list[str] = []

    lines += [
        "",
        "[bold cyan]引导键（-D，须早于 src 加载）[/bold cyan]：",
        "  [cyan]-Droot=PATH[/cyan]        项目根目录",
        "  [cyan]-Ddata=PATH[/cyan]        data 目录（含 config.json）",
        "  [cyan]-Dtype.mode=MODE[/cyan]   类型检查模式（trace / debug /"
        " productive / optimized）",
        "  [cyan]-Dtype.strict=BOOL[/cyan] 边界校验失败是否抛错",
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
        "  配置文件 [cyan]--config FILE[/cyan]"
        "（存在时忽略 data/config.json）",
        "  应急开关 [cyan]--no-plugins[/cyan]"
        "（等价 -cplugin.enabled=false）",
        "  插件配置 [cyan]-cplugin:NS:KEY=VALUE[/cyan]"
        "（本次运行覆盖，不落盘）",
        "",
        "[bold cyan]保留参数与终止符[/bold cyan]：",
        "  上面这些开关（[cyan]-c[/cyan] / [cyan]-D[/cyan] /"
        " [cyan]--config[/cyan] / [cyan]--no-plugins[/cyan]）在 argparse"
        " 之前剥离；",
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
        "[bold cyan]服务[/bold cyan]：",
        "  [cyan]main.py browse --open[/cyan]",
        "  [cyan]main.py -cserver.host=0.0.0.0 -cserver.port=9000 browse[/cyan]",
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
        " [dim]之后不再解析保留参数（-c / -D / --config）[/dim]",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# --override 帮助文本（sources / export 共用）
# --------------------------------------------------------------------------- #

_OVERRIDE_HELP = (
    "临时覆盖源 / 格式的 pipeline（只改 params）。\n"
    "  [category/]NAME[@M1,M2]$PATH=VALUE\n"
    "  NAME$PATH=VALUE          改所有 module 的 params\n"
    "  NAME@M1,M2$PATH=VALUE    改指定 module 的 params\n"
    "category ∈ source/export/pipeline（命令行可省，按命令上下文补）；\n"
    "PATH 支持 dot 与数字索引（a.0.b）；MOD 全数字 = pipeline 索引，\n"
    "否则按 module 名（裸名走\"内置优先 + 唯一匹配\"）。\n"
    "持久化覆盖见 data/overrides/*.json（docs/config.md）。"
)


_GLOBAL_OPTIONS_TEXT = (
    "  [cyan]-cKEY=VALUE[/cyan]        配置覆盖（子命令前后均可）\n"
    "  [cyan]-DKEY=VALUE[/cyan]        引导键（root/data/type.*）\n"
    "  [cyan]--config FILE[/cyan]      指定配置文件\n"
    "  [cyan]--no-plugins[/cyan]       等价 -cplugin.enabled=false\n"
    "  [cyan]--[/cyan]                 其后原样交给命令，不再解析保留参数"
)


_EXIT_HINTS = {
    "browse": "0 成功 · 1 启动/运行失败 · 130 中断",
    "list": "0 成功 · 2 用法 · 4 路径不存在 · 130 中断",
    "read": "0 成功 · 2 用法 · 4 章节不存在 · 130 中断",
    "export": "0 成功 · 2 用法 · 3 配置 · 4 格式/目标不存在 · 8 任务失败 · 130 中断",
    "sources": "0 成功/no-op · 2 用法 · 3 配置 · 4 源不存在 · 6 部分失败 · 1 全部失败 · 130 中断",
    "contributions": "0 成功 · 2 用法 · 3 配置 · 4 目标不存在 · 7 鉴权 · 130 中断",
    "plugins": "0 成功 · 2 用法 · 3 配置 · 4 插件不存在 · 5 依赖/加载 · 6 部分 · 130 中断",
    "scripts": "0 成功 · 2 用法 · 4 脚本不存在 · 5 插件未启用 · 7 鉴权 · 8 任务失败 · 130 中断；脚本退出码原样透传",
    "tokens": "0 成功 · 2 用法 · 3 配置 · 4 token 不存在 · 7 鉴权/内部身份 · 130 中断",
    "tasks": "0 成功 · 2 用法 · 4 任务不存在 · 130 中断",
    "help": "0 成功 · 2 未知主题",
}


def _set_help(parser: RichArgumentParser, cmd: str,
              blocks: list[Any]) -> None:
    parser.help_blocks = [
        *blocks,
        HelpSection("全局选项", f"{cmd}-global-options", _GLOBAL_OPTIONS_TEXT),
        HelpSection("相关退出码", f"{cmd}-exit-codes",
                    _EXIT_HINTS.get(cmd, "")),
    ]


def build_parser(config: Optional[AppConfig] = None) -> RichArgumentParser:
    """构造解析器；``config`` 仅用于帮助文本（``-f`` 的格式名列表）。

    配置由调用方（``cli/_main.py``）构造一次后传入——解析器不再自己读配置
    （那会重复构造 AppConfig，触发重复告警）。
    """
    # epilog 直接给 rich markup：由 RichArgumentParser 原样交给 Rich 渲染
    # （预渲染成字符串就得手写空格对齐，宽字符下会错位）。
    p = RichArgumentParser(
        prog="main.py",
        description="临高启明本地阅读器。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # 「配置覆盖」引言 + 键表（RichTable）+ 其余示例段 + 退出码
    p.help_blocks = [
        HelpSection("配置覆盖", "config",
                    Group(Text.from_markup(_CONFIG_INTRO),
                          _build_config_table())),
        HelpSection("示例与约定", "examples", _build_epilog()),
        HelpSection("退出码", "exit-codes", _build_exit_table()),
    ]

    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    # ---- browse ----
    host_default = (config.snapshot.server.host
                    if config is not None else "127.0.0.1")
    port_default = (config.snapshot.server.port
                    if config is not None else 8000)
    b = sub.add_parser(
        "browse", help="启动本地 Web 阅读器",
        description="启动本地 Web 阅读器；Ctrl+C 停止。")
    b.add_argument("--host", default=None,
                   help=f"监听地址（默认 {host_default}，-cserver.host）")
    b.add_argument("--port", type=int, default=None,
                   help=f"监听端口（默认 {port_default}，-cserver.port）")
    b.add_argument("-o", "--output", default=None,
                   help="WebView 导出完成后额外复制的目录")
    b.add_argument("--open", action="store_true",
                   help="启动后自动打开浏览器")
    _set_help(b, "browse", [])
    b.set_defaults(func=cmd_browse)

    # ---- list ----
    l = sub.add_parser("list", help="列出目录树",
                       description="列出 content/ 下的目录树；省略 PATH = 根。")
    l.add_argument("path", nargs="?", default=None,
                   help="相对 content/ 的目录（省略为根）")
    _set_help(l, "list", [HelpSection(
        "示例", "list-examples",
        "  [cyan]main.py list[/cyan]              # 根目录\n"
        "  [cyan]main.py list Halu/0004[/cyan]    # 指定目录")])
    l.set_defaults(func=cmd_list)

    # ---- read ----
    r = sub.add_parser("read", help="在终端阅读章节",
                       description="在终端阅读单章；图片仍按 URI 鉴权。")
    r.add_argument("path", help="章节 rel，如 0004/0001")
    r.add_argument("--raw", action="store_true",
                   help="只输出正文（不渲染标题 / 作者）")
    _set_help(r, "read", [HelpSection(
        "示例", "read-examples",
        "  [cyan]main.py read Halu/0004/0001[/cyan]\n"
        "  [cyan]main.py read Halu/0004/0001 --raw[/cyan]")])
    r.set_defaults(func=cmd_read)

    # ---- export ----
    # 只读文件里的格式（插件贡献不在帮助文本里；此时 Session 尚未装配）
    fmt_rows: list[FormatItem] = []
    if config is not None:
        try:
            fmt_rows = list(load_formats(config.snapshot.export_config))
        except Exception:
            fmt_rows = []
    fmt_names = ("、".join(str(f.get("id") or "") for f in fmt_rows)
                 or "（见 data/exports.json）")

    e = sub.add_parser(
        "export", help="导出章节为指定格式",
        description="把章节导出为指定格式；-f 必填，插件提供的格式见 "
                    "`main.py contributions list --kind format`。")
    _set_help(e, "export", [
        HelpSection("导出格式", "export-formats",
                    _build_format_table(fmt_rows) if fmt_rows
                    else "未读到格式配置；请检查 data/exports.json。"),
        HelpSection("覆盖规则", "override-rule", _OVERRIDE_HELP),
    ])
    e.add_argument("spec", nargs="*", default=[],
                   help="目标（rel / 范围 / 逗号分隔）；空 = 全部")

    g_out = e.add_argument_group("输出")
    g_out.add_argument("-f", "--format", required=True,
                       help=f"格式 id（可用: {fmt_names}）")
    g_out.add_argument("-o", "--output", default=None,
                       help="导出完成后从 tasks/product 复制到的位置")
    g_out.add_argument("--name", default="", help="输出文件名（不含扩展名）")
    g_out.add_argument("--encoding", type=_encoding, default="utf-8",
                       help="TXT 输出编码（任意 Python 编解码名，如 gb18030）")

    g_page = e.add_argument_group("页面")
    g_page.add_argument("--page-size", default=None,
                        choices=["A4", "A5", "B5", "16K"], help="页面尺寸")
    g_page.add_argument("--margin-top", type=float, default=None,
                        help="上边距（mm）")
    g_page.add_argument("--margin-bottom", type=float, default=None,
                        help="下边距（mm）")
    g_page.add_argument("--margin-left", type=float, default=None,
                        help="左边距（mm）")
    g_page.add_argument("--margin-right", type=float, default=None,
                        help="右边距（mm）")

    g_font = e.add_argument_group("字体与排版")
    g_font.add_argument("--font", default="",
                        help="字体（render 支持时生效）")
    g_font.add_argument("--size", type=float, default=None, help="字号 pt")
    g_font.add_argument("--line-height", type=float, default=None,
                        help="行距倍数")

    g_head = e.add_argument_group("页眉页码")
    g_head.add_argument("--no-header", action="store_true",
                        help="不渲染页眉")
    g_head.add_argument("--no-page-numbers", action="store_true",
                        help="不渲染页码")

    g_adv = e.add_argument_group("高级")
    g_adv.add_argument("--warm-images", dest="warm_images",
                       action="store_true", default=None,
                       help="导出时预热图片（覆盖 -cexport.warm-images）")
    g_adv.add_argument("--no-warm-images", dest="warm_images",
                       action="store_false", default=None,
                       help="导出时不预热、不按需下载图片（缺图渲染为占位符）")
    g_adv.add_argument(
        "--override", action="append", default=[],
        metavar="RULE", type=_override_type,
        help="临时覆盖当前导出格式的 pipeline（NAME 须等于 -f 值）；"
             "语法见下方「覆盖规则」。",
    )
    e.set_defaults(func=cmd_export)

    # ---- sources（子命令式：list / info / update）----
    # 旧名 update 不挂别名：_main.py 在 argparse 之前按首个位置参数拦下
    # （只提示、不执行）——避免出现 "unrecognized arguments" 这类噪声。
    u = sub.add_parser(
        "sources", help="查看 / 更新数据源",
        description="查看数据源配置，或更新内容（update 会触网 / 写盘）。")
    _set_help(u, "sources", [])
    ssub = u.add_subparsers(dest="sources_cmd", required=True,
                            metavar="COMMAND")

    def _add_filters(p: argparse.ArgumentParser) -> None:
        """三个子命令共用的筛选：NAME / 标签 / 到期 / 连续失败上限。"""
        p.add_argument("names", nargs="*", metavar="[NS:]SOURCE",
                       help="目标源（裸名 / ns:name）；省略 = 不按名字筛")
        p.add_argument(
            "-t", "--tag", action="append", nargs="?", const="builtin:default",
            dest="tag", metavar="[TAG]",
            help="按标签选集：-t=a,b 命中 a 或 b；多个 -t 同时满足；"
                 "不带值 = builtin:default（给值请写 -t=X，避免吞掉 NAME）")
        p.add_argument("--out-of-date", action="store_true",
                       help="只保留到期的源（按 update_policy 与锁记录判定）")
        p.add_argument("-f", "--force", action="store_true",
                       help="忽略连续失败上限（不改变到期判定）")

    slist = ssub.add_parser("list", help="列出数据源（可按 NAME / 标签 / 到期筛）")
    _add_filters(slist)
    slist.set_defaults(func=cmd_sources, sources_cmd="list")

    sinfo = ssub.add_parser("info", help="显示源详情（省略 NAME = 全部）")
    _add_filters(sinfo)
    sinfo.set_defaults(func=cmd_sources, sources_cmd="info")

    supd = ssub.add_parser("update", help="真正更新数据源（会触网 / 写盘）")
    _add_filters(supd)
    supd.add_argument("-j", "--jobs", type=int, default=None,
                      help="并行度（默认 2）")
    supd.add_argument(
        "--override", action="append", default=[],
        metavar="[category/]NAME[@MODS]$PATH=VALUE", type=_override_type,
        help=_OVERRIDE_HELP,
    )
    supd.set_defaults(func=cmd_sources, sources_cmd="update")

    # ---- contributions（只读 + 删除 dynamic 条目）----
    ct = sub.add_parser(
        "contributions", help="查看 / 删除动态贡献",
        description="查看静态 / 动态贡献，或删除动态层条目。新增贡献请直接"
                    "编辑 data/plugins/<ns>/contributions.json。")
    _set_help(ct, "contributions", [HelpSection(
        "示例", "contributions-examples",
        "  [cyan]main.py contributions list --kind source[/cyan]\n"
        "  [cyan]main.py contributions info source sudugu:book[/cyan]\n"
        "  [cyan]main.py contributions remove source sudugu:book[/cyan]\n"
        "  [cyan]main.py contributions path[/cyan]")])
    csub = ct.add_subparsers(dest="contributions_cmd", required=True,
                             metavar="COMMAND")

    clist = csub.add_parser("list", help="列出贡献（默认 all 层）")
    clist.add_argument("--layer", choices=["all", "static", "dynamic"],
                       default="all", help="层（默认 all）")
    clist.add_argument("--kind", default="", metavar="KIND",
                       help="类别（source / format / ...）")
    clist.add_argument("--ns", default="", metavar="NS",
                       help="命名空间过滤")
    clist.set_defaults(func=cmd_contributions, contributions_cmd="list")

    cinfo = csub.add_parser("info", help="贡献详情（省略 = 全部）")
    cinfo.add_argument("kind", nargs="?", default="", metavar="KIND")
    cinfo.add_argument("ident", nargs="?", default="", metavar="NS:NAME")
    cinfo.add_argument("--layer", choices=["all", "static", "dynamic"],
                       default="all", help="层（默认 all）")
    cinfo.add_argument("--ns", default="", metavar="NS",
                       help="命名空间过滤（不指定 ident 时）")
    cinfo.set_defaults(func=cmd_contributions, contributions_cmd="info")

    cremove = csub.add_parser("remove", help="删除 dynamic 层的一条贡献")
    cremove.add_argument("kind", metavar="KIND")
    cremove.add_argument("ident", metavar="NS:NAME")
    cremove.set_defaults(func=cmd_contributions, contributions_cmd="remove")

    cpath = csub.add_parser("path", help="显示动态贡献文件路径")
    cpath.add_argument("ns", nargs="?", default="", metavar="NS")
    cpath.set_defaults(func=cmd_contributions, contributions_cmd="path")

    # ---- plugins（子命令式：list / info / check / trust / untrust / config）----
    pl = sub.add_parser(
        "plugins", help="查看 / 管理插件（诊断 + 信任 + 配置）",
        description="只读诊断 + 信任表 + 插件配置；不加载插件代码。")
    _set_help(pl, "plugins", [])
    psub = pl.add_subparsers(dest="plugins_cmd", required=True,
                             metavar="COMMAND")

    psub.add_parser("list", help="列出全部插件（不接受 NAME）") \
        .set_defaults(func=cmd_plugins, plugins_cmd="list")

    pinfo = psub.add_parser("info", help="显示插件详情（省略 NAME = 全部）")
    pinfo.add_argument("names", nargs="*", default=[], metavar="NAME",
                       help="目标插件名（可多个）；省略 = 全部")
    pinfo.set_defaults(func=cmd_plugins, plugins_cmd="info")

    pcheck = psub.add_parser(
        "check", help="只做依赖检查（不执行插件代码）；有缺失时退出码 5")
    pcheck.add_argument("names", nargs="*", default=[], metavar="NAME",
                        help="目标插件名（可多个）；省略 = 全部")
    pcheck.set_defaults(func=cmd_plugins, plugins_cmd="check")

    ptrust = psub.add_parser(
        "trust", help="信任指定插件（写入信任表，需能解析）")
    ptrust.add_argument("names", nargs="+", metavar="NAME",
                        help="目标插件名（可多个）")
    ptrust.set_defaults(func=cmd_plugins, plugins_cmd="trust")

    puntrust = psub.add_parser("untrust", help="取消对指定插件的信任")
    puntrust.add_argument("names", nargs="+", metavar="NAME",
                          help="目标插件名（可多个）")
    puntrust.set_defaults(func=cmd_plugins, plugins_cmd="untrust")

    pconf = psub.add_parser(
        "config", help="查看 / 修改插件配置（data/plugins/<ns>/config.json）")
    pconf.set_defaults(func=cmd_plugins, plugins_cmd="config",
                       config_cmd="list")
    csub = pconf.add_subparsers(dest="config_cmd", metavar="ACTION")

    csub.add_parser("list", help="列出全部插件与已配置的键") \
        .set_defaults(func=cmd_plugins, plugins_cmd="config",
                      config_cmd="list")

    cget = csub.add_parser("get", help="读配置（整份，或某个 dot 键）")
    cget.add_argument("ns", metavar="NS", help="插件命名空间")
    cget.add_argument("key", nargs="?", default=None, metavar="KEY",
                      help="dot 键（省略 = 整份）")
    cget.set_defaults(func=cmd_plugins, plugins_cmd="config",
                      config_cmd="get")

    cset = csub.add_parser("set", help="写配置（值按标量解析：true/整数/浮点/串）")
    cset.add_argument("ns", metavar="NS", help="插件命名空间")
    cset.add_argument("item", metavar="KEY=VALUE")
    cset.set_defaults(func=cmd_plugins, plugins_cmd="config",
                      config_cmd="set")

    cunset = csub.add_parser("unset", help="删除配置项（dot 键）")
    cunset.add_argument("ns", metavar="NS", help="插件命名空间")
    cunset.add_argument("key", metavar="KEY")
    cunset.set_defaults(func=cmd_plugins, plugins_cmd="config",
                        config_cmd="unset")

    # ---- scripts（子命令式：list / info / run）----
    # 单独成命令而不是挂在 plugins 下：plugins 承诺「不 import 插件代码」，
    # 而 run 必须加载并执行（见 cli/commands/scripts.py 的模块 docstring）。
    scr = sub.add_parser(
        "scripts", help="查看 / 执行插件提供的脚本",
        description="查看脚本声明，或执行脚本（会加载插件代码）。")
    _set_help(scr, "scripts", [])
    ssub = scr.add_subparsers(dest="scripts_cmd", required=True,
                              metavar="COMMAND")

    ssub.add_parser("list", help="列出全部脚本（不接受 NAME）") \
        .set_defaults(func=cmd_scripts, scripts_cmd="list")

    sinfo = ssub.add_parser("info", help="显示脚本详情")
    sinfo.add_argument("names", nargs="*", default=[],
                       metavar="[NS:]NAME",
                       help="目标脚本名（可多个）；省略 = 全部")
    sinfo.set_defaults(func=cmd_scripts, scripts_cmd="info")

    srun = ssub.add_parser(
        "run", help="执行脚本（其后的参数原样转交脚本）")
    srun.add_argument("name", metavar="[NS:]NAME", help="目标脚本名")
    srun.add_argument("argv", nargs=argparse.REMAINDER,
                      metavar="ARGS",
                      help="原样转交脚本；首个 -- 之后不再解析保留参数")
    srun.set_defaults(func=cmd_scripts, scripts_cmd="run")

    # ---- tokens（持久化 token 管理；只改盘，不 IPC）----
    tk = sub.add_parser(
        "tokens", help="查看 / 签发 / 吊销 token",
        description="管理 data/lock/tokens.json。改动只对**之后启动**的 browse "
                    "生效；运行中的实例需重启。")
    _set_help(tk, "tokens", [HelpSection(
        "示例", "tokens-examples",
        "  [cyan]main.py tokens list --prefix browse[/cyan]\n"
        "  [cyan]main.py tokens info browse 039f3aa6[/cyan]\n"
        "  [cyan]main.py tokens issue --prefix ext --permissions 'get://content/**'[/cyan]\n"
        "  [cyan]main.py tokens revoke browse[/cyan]\n"
        "  [cyan]main.py tokens prune[/cyan]")])
    tsub = tk.add_subparsers(dest="tokens_cmd", required=True,
                             metavar="COMMAND")

    tlist = tsub.add_parser("list", help="列出 token（不含 ROOT / 内部身份）")
    tlist.add_argument("--prefix", default="", help="按 prefix 过滤")
    tlist.add_argument("--kind", default="",
                       choices=["runtime", "persistent", "ephemeral"],
                       help="按 kind 过滤")
    tlist.add_argument("--long", action="store_true", help="显示完整 digest")
    tlist.set_defaults(func=cmd_tokens, tokens_cmd="list")

    tinfo = tsub.add_parser("info", help="按 prefix + digest 前缀查看详情")
    tinfo.add_argument("prefix", metavar="PREFIX")
    tinfo.add_argument("digest", metavar="DIGEST")
    tinfo.set_defaults(func=cmd_tokens, tokens_cmd="info")

    tissue = tsub.add_parser(
        "issue", help="签发 token（默认 persistent；--ttl 省略 = 不过期）")
    tissue.add_argument("--kind", default="persistent",
                        choices=["runtime", "persistent", "ephemeral"],
                        help="默认 persistent；runtime/ephemeral 随本进程退出失效")
    tissue.add_argument("--prefix", required=True, metavar="PREFIX")
    tissue.add_argument("--permissions", required=True,
                        metavar="P1,P2", help="逗号分隔的 URI 通配符")
    tissue.add_argument("--ttl", type=float, default=None,
                        help="有效期秒数；省略 = 不过期")
    tissue.add_argument("--note", default="", help="备注（审计用）")
    tissue.add_argument(
        "-p", "--print", dest="print_to", nargs="?", const="console",
        default="console", metavar="[console|FILE]",
        help="明文输出位置：console（默认）或文件路径；文件已存在则拒绝")
    tissue.set_defaults(func=cmd_tokens, tokens_cmd="issue")

    trevoke = tsub.add_parser("revoke", help="按 prefix 退区，或按 digest 撤单枚")
    trevoke.add_argument("prefix", metavar="PREFIX")
    trevoke.add_argument("digest", nargs="?", default="", metavar="DIGEST",
                         help="省略 = 撤销整个 prefix 区")
    trevoke.set_defaults(func=cmd_tokens, tokens_cmd="revoke")

    tprune = tsub.add_parser("prune", help="清理已过期 token")
    tprune.set_defaults(func=cmd_tokens, tokens_cmd="prune")

    # ---- tasks（只读查看 + 按策略 prune）----
    ta = sub.add_parser(
        "tasks", help="查看 / 清理任务",
        description="查看任务表与产物，或按 tasks.* 策略清理。"
                    "list/info 只读；不提供 cancel / dry-run / all。")
    _set_help(ta, "tasks", [HelpSection(
        "示例", "tasks-examples",
        "  [cyan]main.py tasks list[/cyan]\n"
        "  [cyan]main.py tasks info export:demo[/cyan]\n"
        "  [cyan]main.py tasks prune[/cyan]")])
    tasub = ta.add_subparsers(dest="tasks_cmd", required=True,
                              metavar="COMMAND")

    talist = tasub.add_parser("list", help="列出任务（只读，标记将清理项）")
    talist.add_argument("--kind", default="", help="按 kind 过滤")
    talist.add_argument("--state", default="", help="按 state 过滤")
    talist.set_defaults(func=cmd_tasks, tasks_cmd="list")

    tainfo = tasub.add_parser("info", help="任务详情（日志 / 产物）")
    tainfo.add_argument("target", metavar="ID|KIND:KEY")
    tainfo.add_argument("--logs", type=int, default=20,
                        help="日志尾部行数（0 = 不显示）")
    tainfo.set_defaults(func=cmd_tasks, tasks_cmd="info")

    taprune = tasub.add_parser("prune", help="按策略清理过期任务与产物")
    taprune.set_defaults(func=cmd_tasks, tasks_cmd="prune")

    # ---- help（主题由 _main 分派，不需要 Session）----
    h = sub.add_parser(
        "help", help="显示帮助（命令名 / 主题 slug）",
        description="不写 TOPIC 显示根帮助；写命令名显示该命令帮助；"
                    "写配置/退出码等 slug 显示根帮助的对应小节。")
    h.add_argument("topic", nargs="?", default=None, metavar="TOPIC",
                   help="命令名或主题 slug（见根帮助末尾目录）")
    _set_help(h, "help", [])
    h.set_defaults(func=lambda _session, _token: None)

    return p


__all__ = ["LEGACY_SOURCES_CMD", "build_parser", "PROJECT_ROOT"]