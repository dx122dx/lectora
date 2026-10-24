# -*- coding: utf-8 -*-
"""argparse 构建：build_parser + epilog 文本。"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Optional

from rich import box
from rich.table import Table
from rich.text import Text

from ..core.config import ALL_FIELDS, AppConfig, load_formats
from ..core.text import validate_encoding
from ._help import RichArgumentParser
from ._overrides import _override_type
from .commands.browse import cmd_browse, cmd_list, cmd_read
from .commands.export import cmd_export
from .commands.plugins import cmd_plugins
from .commands.scripts import cmd_scripts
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
    "[bold cyan]配置覆盖[/bold cyan]：[cyan]-cKEY=VALUE[/cyan]"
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
        "                  [dim]# 更新所有默认源[/dim]",
        "  [cyan]main.py sources update -j 4[/cyan]"
        "             [dim]# 并行度 4[/dim]",
        "  [cyan]main.py sources update sc --override 'sc$max_workers=16'[/cyan]",
        "  [cyan]main.py sources update --override 'lzjluzijie@builtin:get-repo$max_workers=16'[/cyan]",
        "  [dim]（旧名 main.py update 已改名：只提示，不执行）[/dim]",
        "",
        "[bold cyan]导出[/bold cyan]：",
        "  [cyan]main.py export Halu/0004 -f builtin:docx[/cyan]"
        "   [dim]# 整卷[/dim]",
        "  [cyan]main.py export Halu/0004/0001[/cyan]"
        "             [dim]# 单章[/dim]",
        "  [cyan]main.py export Halu/0004/0001-0010[/cyan]"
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
        "                  [dim]# 依赖检查（退出码 1 = 有缺失）[/dim]",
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
    # 「配置覆盖」引言 + 键表（RichTable）+ 其余示例段
    p.help_blocks = [_CONFIG_INTRO, _build_config_table(), _build_epilog()]

    sub = p.add_subparsers(dest="cmd", required=True)

    # ---- browse ----
    b = sub.add_parser(
        "browse", help="启动本地 Web 阅读器")
    b.add_argument("--host", default=None,
                   help="监听地址（默认取 -cserver.host）")
    b.add_argument("--port", type=int, default=None,
                   help="监听端口（默认取 -cserver.port）")
    b.add_argument("-o", "--output", default=None,
                   help="WebView 导出完成后额外复制的目录")
    b.add_argument("--open", action="store_true",
                   help="启动后自动打开浏览器")
    b.set_defaults(func=cmd_browse)

    # ---- list ----
    l = sub.add_parser("list", help="列出目录树")
    l.add_argument("path", nargs="?", default=None,
                   help="相对 content/ 的目录（省略为根）")
    l.set_defaults(func=cmd_list)

    # ---- read ----
    r = sub.add_parser("read", help="在终端阅读章节")
    r.add_argument("path", help="章节 rel，如 0004/0001")
    r.add_argument("--raw", action="store_true",
                   help="只输出正文（不渲染标题 / 作者）")
    r.set_defaults(func=cmd_read)

    # ---- export ----
    # 只读文件里的格式（插件贡献不在帮助文本里；此时 AppContext 尚未装配）
    fmt_names = "（见 data/exports.json）"
    if config is not None:
        try:
            names = [str(f.get("name") or f.get("id") or "") for f in
                     load_formats(config.snapshot.export_config)]
            if names:
                fmt_names = ", ".join(names)
        except Exception:
            pass

    e = sub.add_parser("export", help="导出章节为指定格式")
    e.add_argument("spec", nargs="*", default=[],
                   help="目标（rel / 范围 / 逗号分隔）；空 = 全部")
    e.add_argument("-f", "--format", default="builtin:docx",
                   help=f"格式（可用: {fmt_names}）")
    e.add_argument("-o", "--output", default=None,
                   help="导出完成后从 tasks/product 复制到的位置")
    e.add_argument("--font", default="", help="字体（render 支持时生效）")
    e.add_argument("--size", type=float, default=None, help="字号 pt")
    e.add_argument("--line-height", type=float, default=None, help="行距倍数")
    e.add_argument("--page-size", default=None,
                   choices=["A4", "A5", "B5", "16K"], help="页面尺寸")
    e.add_argument("--margin-top", type=float, default=None)
    e.add_argument("--margin-bottom", type=float, default=None)
    e.add_argument("--margin-left", type=float, default=None)
    e.add_argument("--margin-right", type=float, default=None)
    e.add_argument("--no-header", action="store_true", help="不渲染页眉")
    e.add_argument("--no-page-numbers", action="store_true", help="不渲染页码")
    e.add_argument("--encoding", type=_encoding, default="utf-8",
                   help="TXT 输出编码（任意 Python 编解码名，如 gb18030）")
    e.add_argument("--name", default="", help="输出文件名（不含扩展名）")
    e.add_argument("--warm-images", dest="warm_images",
                   action="store_true", default=None,
                   help="导出时预热图片（覆盖 -cexport.warm-images）")
    e.add_argument("--no-warm-images", dest="warm_images",
                   action="store_false", default=None,
                   help="导出时不预热、不按需下载图片（缺图渲染为占位符）")
    e.add_argument(
        "--override", action="append", default=[],
        metavar="[category/]NAME[@MODS]$PATH=VALUE", type=_override_type,
        help="临时覆盖当前导出格式的 pipeline（NAME 须等于 -f 值）。\n"
             + _OVERRIDE_HELP,
    )
    e.set_defaults(func=cmd_export)

    # ---- sources（子命令式：list / info / update）----
    # 旧名 update 不挂别名：_main.py 在 argparse 之前按首个位置参数拦下
    # （只提示、不执行）——避免出现 "unrecognized arguments" 这类噪声。
    u = sub.add_parser("sources", help="查看 / 更新数据源")
    ssub = u.add_subparsers(dest="sources_cmd", required=True,
                            metavar="COMMAND")

    ssub.add_parser("list", help="列出全部已配置源（不接受 NAME）") \
        .set_defaults(func=cmd_sources, sources_cmd="list")

    sinfo = ssub.add_parser("info", help="显示源详情（省略 NAME = 全部）")
    sinfo.add_argument("names", nargs="*", metavar="[NS:]SOURCE",
                       help="目标源（裸名 / ns:name）；省略 = 全部")
    sinfo.set_defaults(func=cmd_sources, sources_cmd="info")

    supd = ssub.add_parser("update", help="真正更新数据源（会触网 / 写盘）")
    supd.add_argument("names", nargs="*", metavar="[NS:]SOURCE",
                      help="目标源（裸名 / ns:name）；省略 = 全部默认源")
    supd.add_argument("-j", "--jobs", type=int, default=None,
                      help="并行度（默认 2）")
    supd.add_argument(
        "--override", action="append", default=[],
        metavar="[category/]NAME[@MODS]$PATH=VALUE", type=_override_type,
        help=_OVERRIDE_HELP,
    )
    supd.set_defaults(func=cmd_sources, sources_cmd="update")

    # ---- plugins（子命令式：list / info / check / trust / untrust / config）----
    pl = sub.add_parser(
        "plugins", help="查看 / 管理插件（诊断 + 信任 + 配置）")
    psub = pl.add_subparsers(dest="plugins_cmd", required=True,
                             metavar="COMMAND")

    psub.add_parser("list", help="列出全部插件（不接受 NAME）") \
        .set_defaults(func=cmd_plugins, plugins_cmd="list")

    pinfo = psub.add_parser("info", help="显示插件详情")
    pinfo.add_argument("names", nargs="+", metavar="NAME",
                       help="目标插件名（可多个）")
    pinfo.set_defaults(func=cmd_plugins, plugins_cmd="info")

    pcheck = psub.add_parser(
        "check", help="只做依赖检查（不执行插件代码）；有缺失时退出码 1")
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
        "config", help="查看 / 修改插件配置（data/plugins/<ns>.json）")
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
        "scripts", help="查看 / 执行插件提供的脚本")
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

    return p


__all__ = ["LEGACY_SOURCES_CMD", "build_parser", "PROJECT_ROOT"]