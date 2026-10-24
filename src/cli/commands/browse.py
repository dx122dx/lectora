# -*- coding: utf-8 -*-
"""browse / list / read 子命令。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ...core.app_context import AppContext
from ...core.config import AppConfig
from ...core.console import console, err_console, get_logger
from .._lib import app_runtime_token, load_lib

# --------------------------------------------------------------------------- #
# browse
# --------------------------------------------------------------------------- #

def cmd_browse(args: argparse.Namespace, config: AppConfig) -> None:
    log = get_logger("cli.browse")
    host = args.host or config.snapshot.server.host
    port = (args.port if args.port is not None
            else config.snapshot.server.port)
    log.debug("cmd_browse host=%r port=%r output=%r open=%s",
              host, port, args.output, args.open)

    from ...webview.server import serve
    output = (Path(args.output).expanduser().resolve()
              if args.output else None)
    lib = load_lib(config, args.plugin_registry)
    env = AppContext.current()
    if (err := env.sources_error()) is not None:
        err_console.print(f"[yellow]提示：数据源配置存在问题。\n  {err}[/yellow]")
    if (err := env.formats_error()) is not None:
        err_console.print(f"[yellow]提示：导出格式配置存在问题。\n  {err}[/yellow]")
    serve(lib, env.tasks_dir, host=host, port=port,
          open_browser=args.open, output_dir=output)


# --------------------------------------------------------------------------- #
# list
# --------------------------------------------------------------------------- #

def _print_node(n: dict, indent: int) -> None:
    pad = "   " * indent
    src = f"  [dim]［{n['source']}］[/dim]" if n.get("source") else ""
    extra = (f"[dim]（{n['n']} 篇）[/dim]"
             if n["kind"] == "dir" and n.get("n") else "")
    if n["kind"] == "dir":
        console.print(
            f"{pad}[cyan]▸ {n['name']}[/cyan]  {n['title']}{src}{extra}")
    else:
        console.print(f"{pad}· {n['name']}  {n['title']}{src}")


def cmd_list(args: argparse.Namespace, config: AppConfig) -> None:
    get_logger("cli.list").debug("cmd_list path=%r", args.path)
    lib = load_lib(config, args.plugin_registry)
    if args.path is None:
        root = lib.root_node()
        src = f" ［{root['source']}］" if root.get("source") else ""
        desc = (f"  - {root['description']}"
                if root.get("description") else "")
        console.print(
            f"[bold cyan]▸ {root['title']}[/bold cyan]{src}{desc}")
        for c in lib.children("", 0, 250)["children"]:
            _print_node(c, 1)
        return
    for c in lib.children(args.path.strip("/"), 0, 250)["children"]:
        _print_node(c, 0)


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #

def cmd_read(args: argparse.Namespace, config: AppConfig) -> None:
    get_logger("cli.read").debug("cmd_read path=%r raw=%s",
                                 args.path, args.raw)
    lib = load_lib(config, args.plugin_registry)
    # 身份显式传：渲染正文里的图片 URI 用 CLI 自己的 runtime token 鉴权
    c = lib.get_md(args.path.strip("/"), token=app_runtime_token())
    if not c:
        err_console.print(f"[red]未找到 {args.path}[/red]")
        sys.exit(1)
    if args.raw:
        console.print(c["body"])
        return
    console.print(f"[bold]{c['title']}[/bold]")
    if c["meta"].get("author"):
        console.print(f"[dim]作者：{c['meta']['author']}[/dim]")
    console.print("[dim]" + "=" * 40 + "[/dim]")
    console.print(c["text"])


__all__ = ["cmd_browse", "cmd_list", "cmd_read"]