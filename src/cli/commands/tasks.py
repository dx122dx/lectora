# -*- coding: utf-8 -*-
"""tasks：只读查看 + 按策略 prune（不提供 cancel / dry-run / all）。"""
from __future__ import annotations

from typing import Optional

from ...core.console import console, get_logger
from ...core.session import Session
from ...security import TokenLike
from ...task import (TaskManager, TaskSnapshot, default_task_policy,
                      task_policy_from_config)
from .._errors import fail
from .._exit import Exit
from .._render import emit, table


def _manager(session: Session) -> TaskManager:
    policy = (task_policy_from_config(session.config)
              or default_task_policy())
    # 关键：不在构造时 cleanup；list/info 必须只读。
    return TaskManager(policy=policy)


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


def cmd_tasks(session: Session, token: TokenLike | None) -> None:
    """查看 / 清理任务；不需要身份（``token`` 为统一签名保留）。"""
    args = session.args
    action = str(getattr(args, "tasks_cmd", "") or "")
    log = get_logger("cli.tasks")
    log.debug("tasks action=%s", action)
    mgr = _manager(session)

    if action == "list":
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
        return

    if action == "info":
        target = str(getattr(args, "target", "") or "")
        snap = _find(mgr.list(), target)
        if snap is None:
            fail(Exit.NOT_FOUND, f"未找到任务：{target}")
        console.print(f"[cyan]▸ {snap['title'] or snap['key']}[/cyan]")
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
        return

    if action == "prune":
        n = mgr.cleanup(force_sweep=True)
        console.print(f"[green]已清理任务：{n} 个[/green]")
        return

    fail(Exit.USAGE, f"未知 tasks 动作：{action}")


__all__ = ["cmd_tasks"]
