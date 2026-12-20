# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""CLI 视图层：HelpSection、目录、分页输出、表格。

- 文本示例走宽 console（避免示例被终端折行）；
- 表格走真实终端宽度（Rich 才会正确折行/对齐）；
- 长短输出统一经 :func:`emit`，短内容不弹 pager。
"""
from __future__ import annotations

import io
import os
import sys
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

from lectora.typecheck import FreeDict
from lectora.utils.console import tree_marker

from rich.console import RenderableType

from rich.console import Console
from rich.table import Table

from .pager import page_text


@dataclass(frozen=True)
class HelpSection:
    """帮助的一节：标题 + 稳定 slug + 任意 Rich renderable / 文本。"""

    title: str
    slug: str
    body: Any


def _want_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


def render_to_text(renderable: Any, *, width: Optional[int] = None,
                   soft_wrap: bool = False, color: Optional[bool] = None
                   ) -> str:
    buf = io.StringIO()
    console = Console(
        file=buf, width=width, soft_wrap=soft_wrap,
        force_terminal=_want_color() if color is None else color,
        color_system="standard", highlight=False)
    console.print(renderable)
    return buf.getvalue()


def emit_text(text: str) -> None:
    sys.stdout.write(text)
    try:
        sys.stdout.flush()
    except Exception:  # noqa: BLE001
        pass


def emit(renderable: Any, *, page: bool = True,
         width: Optional[int] = None) -> None:
    """渲染一次；长内容交给 pager，短内容/非 TTY 直接写 stdout。"""
    text = render_to_text(renderable, width=width)
    if page and page_text(text):
        return
    emit_text(text)


def print_toc(console: Console, sections: Sequence[HelpSection],
              *, hint: Optional[Callable[[HelpSection], str]] = None
              ) -> None:
    if not sections:
        return
    console.print()
    console.print("[bold]目录[/bold]")
    for i, section in enumerate(sections, 1):
        tail = f"  [dim]{hint(section)}[/dim]" if hint else ""
        console.print(f"  {i:>2}. {section.title}{tail}")


def table(rows: Sequence[FreeDict], columns: Sequence[tuple[str, str]],
          *, title: str = "") -> Table:
    t = Table(title=title or None, box=None, show_header=True,
              header_style="bold cyan", expand=False)
    for _key, label in columns:
        t.add_column(label)
    for row in rows:
        t.add_row(*(str(row.get(key, "")) for key, _ in columns))
    return t


def emit_sections(title: str, sections: Sequence[tuple[str, RenderableType]],
                  *,
                  toc_hint: Optional[Callable[[str, int], str]] = None,
                  page: bool = True) -> None:
    """逐节输出，末尾目录；用于 plugins/sources/scripts/contributions info。"""
    from .pager import needs_page

    buf = io.StringIO()
    console = Console(file=buf, width=None, soft_wrap=False,
                      force_terminal=_want_color(), color_system="standard",
                      highlight=False)
    if title:
        console.print(f"[bold]{title}[/bold]")
    for i, (name, body) in enumerate(sections, 1):
        console.print()
        console.print(f"[bold cyan]{tree_marker()} {name}[/bold cyan]")
        console.print(body)
    if len(sections) > 1:
        console.print()
        console.print("[bold]目录[/bold]")
        for i, (name, _body) in enumerate(sections, 1):
            tail = f"  [dim]{toc_hint(name, i)}[/dim]" if toc_hint else ""
            console.print(f"  {i:>2}. {name}{tail}")
    text = buf.getvalue()
    if page and needs_page(text) and page_text(text):
        return
    emit_text(text)


def format_table(rows: Sequence[FreeDict]) -> Table:
    """导出格式表（id / 名称 / 说明）。"""
    from rich import box
    from rich.text import Text

    t = Table(box=box.SIMPLE_HEAD, show_edge=False, padding=(0, 1),
              expand=False)
    t.add_column("ID", style="cyan", no_wrap=True)
    t.add_column("名称", no_wrap=True)
    t.add_column("说明", overflow="fold")
    for row in rows:
        t.add_row(Text(str(row.get("id") or "")),
                  Text(str(row.get("name") or "")),
                  Text(str(row.get("description") or "")))
    return t


__all__ = ["HelpSection", "render_to_text", "emit", "emit_text",
           "print_toc", "table", "emit_sections", "format_table"]
