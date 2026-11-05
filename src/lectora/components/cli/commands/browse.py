# -*- coding: utf-8 -*-
"""browse / list / read 子命令。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from lectora.utils.console import console, err_console, get_logger
from lectora.core.session import Session
from lectora.facade import Facade, FacadeError, FacadeNotFound
from lectora.components.security import TokenLike
from lectora.typecheck import FreeDict
from ..errors import fail, fail_from_facade
from ..exit import Exit

# --------------------------------------------------------------------------- #
# browse
# --------------------------------------------------------------------------- #

def cmd_browse(session: Session, token: TokenLike | None,
               args: argparse.Namespace) -> None:
    config = session.config
    log = get_logger("cli.browse")
    host = args.host or config.snapshot.server.host
    port = (args.port if args.port is not None
            else config.snapshot.server.port)
    log.debug("cmd_browse host=%r port=%r output=%r open=%s",
              host, port, args.output, args.open)

    from lectora.webview.server import serve
    output = (Path(args.output).expanduser().resolve()
              if args.output else None)
    if (err := session.sources.error()) is not None:
        err_console.print(f"[yellow]提示：数据源配置存在问题。\n  {err}[/yellow]")
    if (err := session.formats.error()) is not None:
        err_console.print(f"[yellow]提示：导出格式配置存在问题。\n  {err}[/yellow]")
    serve(session, token, host=host, port=port,
          open_browser=args.open, output_dir=output)


# --------------------------------------------------------------------------- #
# list
# --------------------------------------------------------------------------- #

def _meta_of(ch: Any) -> FreeDict:
    """章节的 ``meta``（TypedDict 的键可能缺失，一律降级成空 dict）。"""
    meta = ch.get("meta")
    return meta if isinstance(meta, dict) else {}


def _print_node(n: Any, indent: int) -> None:
    pad = "   " * indent
    src = f"  [dim]［{n['source']}］[/dim]" if n.get("source") else ""
    extra = (f"[dim]（{n['n']} 篇）[/dim]"
             if n.get("kind") == "dir" and n.get("n") else "")
    if n.get("kind") == "dir":
        console.print(
            f"{pad}[cyan]▸ {n.get('name', '')}[/cyan]  {n.get('title', '')}"
            f"{src}{extra}")
    else:
        console.print(f"{pad}· {n.get('name', '')}  {n.get('title', '')}{src}")


def cmd_list(session: Session, token: TokenLike | None,
             args: argparse.Namespace) -> None:
    get_logger("cli.list").debug("cmd_list path=%r", args.path)
    content = Facade(token).content
    if args.path is None:
        root = content.root()
        meta = _meta_of(root)
        title = str(meta.get("title") or root.get("title") or "根目录")
        src = f" ［{meta['source']}］" if meta.get("source") else ""
        desc = (f"  - {meta['description']}"
                if meta.get("description") else "")
        console.print(f"[bold cyan]▸ {title}[/bold cyan]{src}{desc}")
        for c in content.children("", limit=250).get("children") or []:
            _print_node(c, 1)
        return
    rel = args.path.strip("/")
    if not content.exists(rel):
        fail(Exit.NOT_FOUND, f"未找到 {args.path}")
    for c in content.children(rel, limit=250).get("children") or []:
        _print_node(c, 0)


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #

def cmd_read(session: Session, token: TokenLike | None,
             args: argparse.Namespace) -> None:
    get_logger("cli.read").debug("cmd_read path=%r raw=%s",
                                 args.path, args.raw)
    # 身份显式传：渲染正文里的图片 URI 用入口授予的只读身份鉴权
    try:
        c = Facade(token).content.read(args.path.strip("/"))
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


__all__ = ["cmd_browse", "cmd_list", "cmd_read"]
