# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""browse / list / read 命令节点。"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lectora.components.catalog.component import (FormatsComponent,
                                              SourcesComponent)
from lectora.components.config.component import ConfigComponent
from lectora.facade import Facade, FacadeError, FacadeNotFound
from lectora.typecheck import FreeDict
from lectora.utils.console import (console, err_console, get_logger,
                                   tree_marker)

from ..api import Cli
from ..component import CLI_PERMISSIONS
from ..errors import fail, fail_from_facade
from ..exit import Exit
from ..node import CommandNodeBase
from ..render import HelpSection

if TYPE_CHECKING:
    from lectora.components.config import AppConfig
    from lectora.components.content.library import TreeNode


@Cli.register("browse", permissions=CLI_PERMISSIONS,
              help="启动本地 Web 阅读器",
              description="启动本地 Web 阅读器；Ctrl+C 停止。")
class BrowseCommandNode(CommandNodeBase):
    exit_hints = "0 成功 · 1 启动/运行失败 · 130 中断"

    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        host = (config.snapshot.server.host
                if config is not None else "127.0.0.1")
        port = (config.snapshot.server.port
                if config is not None else 8000)
        parser.add_argument("--host", default=None,
                            help=f"监听地址（默认 {host}，-cserver.host）")
        parser.add_argument("--port", type=int, default=None,
                            help=f"监听端口（默认 {port}，-cserver.port）")
        parser.add_argument("-o", "--output", default=None,
                            help="WebView 导出完成后额外复制的目录")
        parser.add_argument("--open", action="store_true",
                            help="启动后自动打开浏览器")

    def run(self, args: argparse.Namespace) -> None:
        session = self.session
        config = session.get[ConfigComponent]()
        log = get_logger("cli.browse")
        host = args.host or config.snapshot.server.host
        port = (args.port if args.port is not None
                else config.snapshot.server.port)
        log.debug("browse host=%r port=%r output=%r open=%s",
                  host, port, args.output, args.open)

        from lectora.webview.server import serve
        output = (Path(args.output).expanduser().resolve()
                  if args.output else None)
        if (err := session.get[SourcesComponent]().error()) is not None:
            err_console.print(f"[yellow]提示：数据源配置存在问题。\n  {err}[/yellow]")
        if (err := session.get[FormatsComponent]().error()) is not None:
            err_console.print(f"[yellow]提示：导出格式配置存在问题。\n  {err}[/yellow]")
        serve(session, self._token, host=host, port=port,
              open_browser=args.open, output_dir=output)


def _meta_of(ch: Any) -> FreeDict:
    """章节的 ``meta``（TypedDict 的键可能缺失，一律降级成空 dict）。"""
    meta = ch.get("meta")
    return meta if isinstance(meta, dict) else {}


def _print_node(n: "TreeNode", indent: int) -> None:
    pad = "   " * indent
    src = f"  [dim]［{n['source']}］[/dim]" if n["source"] else ""
    extra = ""
    if n["kind"] == "dir":
        count = n.get("n")
        if count:
            extra = f"[dim]（{count} 篇）[/dim]"
    if n["kind"] == "dir":
        console.print(
            f"{pad}[cyan]{tree_marker()} {n['name']}[/cyan]  {n['title']}"
            f"{src}{extra}")
    else:
        console.print(f"{pad}· {n['name']}  {n['title']}{src}")


@Cli.register("list", permissions=CLI_PERMISSIONS, help="列出目录树",
              description="列出 content/ 下的目录树；省略 PATH = 根。")
class ListCommandNode(CommandNodeBase):
    exit_hints = "0 成功 · 2 用法 · 4 路径不存在 · 130 中断"
    help_blocks = (
        HelpSection("示例", "list-examples",
                    "  [cyan]main.py list[/cyan]              # 根目录\n"
                    "  [cyan]main.py list Halu/0004[/cyan]    # 指定目录"),
    )

    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("path", nargs="?", default=None,
                            help="相对 content/ 的目录（省略为根）")

    def run(self, args: argparse.Namespace) -> None:
        session = self.session
        get_logger("cli.list").debug("list path=%r", args.path)
        content = Facade(self._token).content
        if args.path is None:
            root = content.root()
            meta = _meta_of(root)
            title = str(meta.get("title") or root.get("title") or "根目录")
            src = f" ［{meta['source']}］" if meta.get("source") else ""
            desc = (f"  - {meta['description']}"
                    if meta.get("description") else "")
            console.print(f"[bold cyan]{tree_marker()} {title}[/bold cyan]{src}{desc}")
            for c in content.children("", limit=250)["children"]:
                _print_node(c, 1)
            return
        rel = args.path.strip("/")
        if not content.exists(rel):
            fail(Exit.NOT_FOUND, f"未找到 {args.path}")
        for c in content.children(rel, limit=250)["children"]:
            _print_node(c, 0)


@Cli.register("read", permissions=CLI_PERMISSIONS, help="在终端阅读章节",
              description="在终端阅读单章；图片仍按 URI 鉴权。")
class ReadCommandNode(CommandNodeBase):
    exit_hints = "0 成功 · 2 用法 · 4 章节不存在 · 130 中断"
    help_blocks = (
        HelpSection("示例", "read-examples",
                    "  [cyan]main.py read Halu/0004/0001[/cyan]\n"
                    "  [cyan]main.py read Halu/0004/0001 --raw[/cyan]"),
    )

    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("path", help="章节 rel，如 0004/0001")
        parser.add_argument("--raw", action="store_true",
                            help="只输出正文（不渲染标题 / 作者）")

    def run(self, args: argparse.Namespace) -> None:
        get_logger("cli.read").debug("read path=%r raw=%s",
                                     args.path, args.raw)
        # 身份显式传：渲染正文里的图片 URI 用本节点的管理身份鉴权
        try:
            c = Facade(self._token).content.read(args.path.strip("/"))
        except FacadeNotFound:
            fail(Exit.NOT_FOUND, f"未找到 {args.path}")
        except FacadeError as e:
            fail_from_facade(e, what="读取章节失败")
        if args.raw:
            console.print(c.get("body") or "")
            return
        meta = _meta_of(c)
        console.print(f"[bold]{c.get('title') or ''}[/bold]")
        if meta.get("author"):
            console.print(f"[dim]作者：{meta['author']}[/dim]")
        console.print("[dim]" + "=" * 40 + "[/dim]")
        console.print(c.get("text") or "")


__all__ = ["BrowseCommandNode", "ListCommandNode", "ReadCommandNode"]
