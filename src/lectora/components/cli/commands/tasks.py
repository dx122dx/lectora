# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""tasks 命令节点：只读查看 + 按策略 prune（不提供 cancel / dry-run / all）。"""
from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Optional

from lectora.components.task import TaskSnapshot
from lectora.components.task.component import TaskComponent
from lectora.utils.console import console, get_logger, tree_marker

from ..api import Cli
from ..errors import fail
from ..exit import Exit
from ..node import CommandNodeBase
from ..render import HelpSection, emit, table

if TYPE_CHECKING:
    from lectora.components.config import AppConfig


def _fmt_elapsed(seconds: float) -> str:
    s = int(max(0.0, seconds))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{(s % 3600) // 60:02d}m"


def _find(snaps: list[TaskSnapshot], token: str) -> Optional[TaskSnapshot]:
    token = str(token or "").strip()
    if not token:
        return None
    for s in snaps:
        if s["id"] == token:
            return s
    if ":" in token:
        kind, _, key = token.partition(":")
        for s in snaps:
            if s["kind"] == kind and s["key"] == key:
                return s
    return None


@Cli.register("tasks", help="查看 / 清理任务",
              description="查看任务表与产物，或按 tasks.* 策略清理。"
                          "list/info 只读；不提供 cancel / dry-run / all。")
class TasksCommandNode(CommandNodeBase):
    dest = "tasks_cmd"
    exit_hints = "0 成功 · 2 用法 · 4 任务不存在 · 130 中断"
    help_blocks = (
        HelpSection("示例", "tasks-examples",
                    "  [cyan]main.py tasks list[/cyan]\n"
                    "  [cyan]main.py tasks info export:demo[/cyan]\n"
                    "  [cyan]main.py tasks prune[/cyan]"),
    )


@TasksCommandNode.register("list", help="列出任务（只读，标记将清理项）")
class TasksListCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("--kind", default="", help="按 kind 过滤")
        parser.add_argument("--state", default="", help="按 state 过滤")

    def run(self, args: argparse.Namespace) -> None:
        get_logger("cli.tasks").debug("tasks list")
        mgr = self.session.get[TaskComponent]()
        snaps = mgr.list(kind=str(getattr(args, "kind", "") or ""),
                         state=str(getattr(args, "state", "") or ""))
        if not snaps:
            console.print("[dim]（没有任务）[/dim]")
            return
        expired = mgr.expired_keys()
        rows = [{
            "kind": s["kind"],
            "key": s["key"],
            "state": s["state"],
            "elapsed": _fmt_elapsed(float(s["elapsed"])),
            "files": str(len(s["files"])),
            "prune": "是" if (s["kind"], s["key"]) in expired else "",
            "title": s["title"],
        } for s in snaps]
        emit(table(rows, [("kind", "KIND"), ("key", "KEY"),
                          ("state", "STATE"), ("elapsed", "用时"),
                          ("files", "产物"), ("prune", "将清理"),
                          ("title", "标题")]))


@TasksCommandNode.register("info", help="任务详情（日志 / 产物）")
class TasksInfoCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("target", metavar="ID|KIND:KEY")
        parser.add_argument("--logs", type=int, default=20,
                            help="日志尾部行数（0 = 不显示）")

    def run(self, args: argparse.Namespace) -> None:
        get_logger("cli.tasks").debug("tasks info")
        mgr = self.session.get[TaskComponent]()
        target = str(getattr(args, "target", "") or "")
        snap = _find(mgr.list(), target)
        if snap is None:
            fail(Exit.NOT_FOUND, f"未找到任务：{target}")
        console.print(f"[cyan]{tree_marker()} {snap['title'] or snap['key']}[/cyan]")
        console.print(f"  id      : {snap['id']}")
        console.print(f"  kind/key: {snap['kind']}:{snap['key']}")
        console.print(f"  状态    : {snap['state']} / {snap['phase']}")
        console.print(f"  进度    : {snap['done']}/{snap['total']} "
                      f"{snap['current']}")
        console.print(f"  用时    : {_fmt_elapsed(float(snap['elapsed']))}")
        console.print(f"  产物    : {len(snap['files'])} 个")
        for name in sorted(snap["files"]):
            console.print(f"    {name}")
        if snap["error"]:
            console.print(f"  [red]错误    : {snap['error']}[/red]")
        n = int(getattr(args, "logs", 20) or 20)
        if n < 0:
            fail(Exit.USAGE, "--logs 不能为负数")
        if n > 0 and snap["logs"]:
            console.print("[bold]日志（尾部）[/bold]")
            for line in snap["logs"][-n:]:
                console.print(f"  [dim]{line}[/dim]")


@TasksCommandNode.register("prune", help="按策略清理过期任务与产物")
class TasksPruneCommandNode(CommandNodeBase):
    def run(self, args: argparse.Namespace) -> None:
        get_logger("cli.tasks").debug("tasks prune")
        n = self.session.get[TaskComponent]().cleanup(force_sweep=True)
        console.print(f"[green]已清理任务：{n} 个[/green]")


__all__ = ["TasksCommandNode", "TasksInfoCommandNode",
           "TasksListCommandNode", "TasksPruneCommandNode"]
