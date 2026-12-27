# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""scripts 命令节点：``list``（列表）/ ``info``（详情）/ ``run``（执行）。

形态对齐 ``sources``：``list`` / ``info`` 只读声明就能展示，``run`` 才是会执行
插件代码的路径。

**为什么另立顶级命令、不挂在 ``plugins`` 下**：``plugins`` 承诺「不 import 插件
代码」（只读诊断 + 信任管理 + 配置），而 ``run`` 必须加载并执行 —— 把执行塞进去
会让那条不变式名存实亡。执行能力因此单独成命令，并沿用既有的插件信任流程
（未信任的插件首次使用照旧在控制台询问，由 ``load_plugins`` 统一处理）。
"""
from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING, Optional

from lectora.components.contribution import Contribution, Contributions
from lectora.components.contribution.component import ContributionsComponent
from lectora.components.plugin.component import PluginRegistryComponent
from lectora.components.plugin.registry import PluginRegistry
from lectora.components.plugin.script import (PluginScript, ScriptContext,
                                              derive_script_token)
from lectora.components.plugin.script_kind import SCRIPT_KIND
from lectora.components.plugin.component import PluginViewComponent
from lectora.components.resource.component import UriRegistryComponent
from lectora.components.security import TokenLike
from lectora.components.task import Task
from lectora.components.task.component import TaskComponent
from lectora.core.session import Session
from lectora.utils.console import (console, err_console, get_logger,
                                   tree_marker)
from lectora.utils.identifier import IdentifierError

from ..api import Cli
from ..component import CLI_PERMISSIONS
from ..exit import Exit
from ..node import CommandNodeBase
from ..render import emit_sections

if TYPE_CHECKING:
    from lectora.components.config import AppConfig

_log = get_logger("cli.scripts")


# --------------------------------------------------------------------------- #
# 取表 / 提示
# --------------------------------------------------------------------------- #

def _table(session: Session) -> Contributions:
    """当前 Session 的贡献登记表（与插件加载共享同一实例）。"""
    return session.get[ContributionsComponent]()


def _disabled_hint() -> None:
    err_console.print(
        "[yellow]插件未启用（-cplugin.enabled=false）："
        "脚本都由插件提供，没有可用的脚本。[/yellow]")


def _show_unloaded(registry: Optional[PluginRegistry]) -> None:
    """列出**没加载成功**的插件及原因 —— 脚本"找不到"时最该看的就是这几行。"""
    reg = registry
    if reg is None:
        return
    for ns in sorted(reg.status):
        state = reg.status[ns]
        if state == "ok":
            continue
        err_console.print(f"[yellow]未加载的插件 {ns}：{state}[/yellow]")
        if state == "untrusted":
            err_console.print(
                f"[dim]  先信任它：main.py plugins trust {ns}[/dim]")


def _resolve_script(table: Contributions,
                    name: str) -> Optional[Contribution]:
    """按 ``ns:bare`` / 裸名解析脚本（裸名走内置优先 + 插件唯一匹配）。"""
    try:
        return table.resolve(SCRIPT_KIND.id, name)
    except (IdentifierError, ValueError) as e:
        err_console.print(f"[red]未找到脚本：{name}[/red]")
        err_console.print(f"[dim]  {e}[/dim]")
        return None


def _script_argv(args: argparse.Namespace) -> list[str]:
    """脚本 argv：``REMAINDER`` 结果 + 首个 ``--`` 之后的**逐字**尾段。

    argparse 对 ``--`` 的处理不一致（尾段前没有别的 token 时它吃掉分隔符、有
    token 时又把分隔符留在 REMAINDER 里），所以以 ``extract_reserved`` 给出的
    逐字尾段为准重建：分隔符之前的部分取 REMAINDER，之后一律用尾段 ——
    契约是「``--`` 之后写什么，脚本就收到什么」。
    """
    argv = [str(a) for a in (getattr(args, "argv", None) or [])]
    raw_tail = getattr(args, "reserved_tail", None)
    if raw_tail is None:
        # 生产路径下 Cli 已把首个裸 ``--`` 之后的 token 摘走，这里本不该出现
        # 分隔符；出现了说明调用方绕过了注入 —— 兜掉它（脚本要字面量 ``--``
        # 时尾段是 ``["--"]``，走的是下面那条分支）。
        if "--" in argv:
            _log.debug("REMAINDER 里出现分隔符但未注入尾段：%r", argv)
            return argv[:argv.index("--")]
        return argv
    tail = [str(a) for a in raw_tail]
    if "--" in argv:
        return [*argv[:argv.index("--")], *tail]
    if argv[len(argv) - len(tail):] == tail:
        return argv                     # argparse 已把分隔符吃掉，argv 就是答案
    return [*argv, *tail]


# --------------------------------------------------------------------------- #
# list / info
# --------------------------------------------------------------------------- #

def _list_scripts(session: Session,
                  registry: Optional[PluginRegistry]) -> int:
    if registry is None:
        _disabled_hint()
        return 0
    table = _table(session)
    items = table.list(SCRIPT_KIND.id)
    if not items:
        console.print("[dim]没有插件提供脚本。[/dim]")
        _show_unloaded(registry)
        return 0
    console.print(f"[bold]插件脚本（{len(items)} 个）：[/bold]")
    for c in items:
        usage = c.data.manifest.usage
        # 名称缺失时显示 id 的裸名部分（display_name：回落只发生在展示层）
        console.print(f"  [cyan]{c.display_name}[/cyan]  "
                      f"[dim]{c.ident.qualified}[/dim]  {c.description}")
        if usage:
            console.print(f"    [dim]用法: {usage}[/dim]")
    _show_unloaded(registry)
    return 0


def _info_text(c: Contribution) -> str:
    m = c.data.manifest
    perms = m.uri_permissions
    return "\n".join([
        f"标识    : {c.ident.qualified}",
        f"描述    : {c.description}",
        f"用法    : {m.usage or '（未声明）'}",
        "所需权限: " + (", ".join(perms) if perms
                        else "（无：碰不到任何资源）"),
        f"来源    : {c.source}",
    ])


def _print_info(c: Contribution) -> None:
    console.print(f"[cyan]{tree_marker()} {c.display_name}[/cyan]")
    console.print(_info_text(c))


def _info_scripts(session: Session, registry: Optional[PluginRegistry],
              names: list[str]) -> int:
    if registry is None:
        _disabled_hint()
        return int(Exit.DEPENDENCY)
    table = _table(session)

    picked: list[Contribution] = []
    if names:
        bad = False
        for n in names:
            c = _resolve_script(table, n)
            if c is None:
                bad = True
                continue
            picked.append(c)
        if bad:
            return int(Exit.NOT_FOUND)
    else:
        picked = table.list(SCRIPT_KIND.id)

    if not picked:
        console.print("[dim]没有插件提供脚本。[/dim]")
        _show_unloaded(registry)
        return 0
    if len(picked) == 1:
        _print_info(picked[0])
        return 0
    emit_sections(
        "脚本详情",
        [(c.display_name, _info_text(c)) for c in picked],
        toc_hint=lambda _name, i: f"main.py scripts info {picked[i - 1].ident.qualified}")
    return 0


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #

def _run_script(session: Session, token: TokenLike,
             args: argparse.Namespace) -> int:
    registry = session.maybe[PluginRegistryComponent]()
    if registry is None:
        _disabled_hint()
        return int(Exit.DEPENDENCY)
    table = _table(session)

    target = str(getattr(args, "name", "") or "")
    contrib = _resolve_script(table, target)
    if contrib is None:
        _show_unloaded(registry)
        return int(Exit.NOT_FOUND)
    script = contrib.data
    if not isinstance(script, PluginScript):
        err_console.print(
            f"[red]{contrib.qualified_name} 不是可执行脚本[/red]")
        return int(Exit.USAGE)

    ns = contrib.ident.namespace
    argv = _script_argv(args)

    # 由本节点的管理身份派生**最小权限**凭证：脚本能碰到的资源 = 它在
    # uri_permissions 里声明的那几条。
    script_token = derive_script_token(token, ns, script)
    if script_token is None:
        err_console.print(
            f"[red]无法为 {contrib.qualified_name} 派生凭证："
            f"缺少可用的管理身份[/red]")
        return int(Exit.DENIED)

    mgr = session.get[TaskComponent]()
    task = mgr.create("script", contrib.qualified_name,
                      title=f"脚本 {contrib.qualified_name}",
                      token=token, render=True)
    task.adopt_token(script_token)   # 收尾按名字区撤销（派生 token 相应撤销）

    from lectora.facade import Facade

    box: dict[str, int] = {}

    def _run(t: Task) -> None:
        ctx = ScriptContext(
            reader=Facade(script_token,
                          registry=session.get[UriRegistryComponent]()),
            ident=contrib.ident,
            settings=session.get[PluginViewComponent]().settings.load(ns),
            progress=t.sink,
        )
        _log.info("脚本执行 %s argv=%r", contrib.qualified_name, argv)
        try:
            box["code"] = script.run(ctx, argv)
        except Exception:
            _log.exception("脚本 %s 执行异常", contrib.qualified_name)
            raise

    mgr.submit(task, _run)
    snap = task.wait()
    if snap.get("state") != "done":
        err_console.print(
            f"[red]脚本执行失败：{snap.get('error') or snap.get('state')}[/red]")
        err_console.print("[dim]加 -clog.level=DEBUG 可看完整堆栈[/dim]")
        return int(Exit.TASK)

    code = box.get("code")
    if code is None:
        return 0
    try:
        return int(code)
    except (TypeError, ValueError):
        err_console.print(f"[red]脚本返回了非整数退出码：{code!r}[/red]")
        return int(Exit.FAIL)


@Cli.register("scripts", help="查看 / 执行插件提供的脚本",
              description="查看脚本声明，或执行脚本（会加载插件代码）。")
class ScriptsCommandNode(CommandNodeBase):
    dest = "scripts_cmd"
    exit_hints = ("0 成功 · 2 用法 · 4 脚本不存在 · 5 插件未启用 · 7 鉴权 · "
                  "8 任务失败 · 130 中断；脚本退出码原样透传")


@ScriptsCommandNode.register("list", help="列出全部脚本（不接受 NAME）")
class ScriptsListCommandNode(CommandNodeBase):
    def run(self, args: argparse.Namespace) -> None:
        sys.exit(_list_scripts(
            self.session, self.session.maybe[PluginRegistryComponent]()))


@ScriptsCommandNode.register("info", help="显示脚本详情")
class ScriptsInfoCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("names", nargs="*", default=[],
                            metavar="[NS:]NAME",
                            help="目标脚本名（可多个）；省略 = 全部")

    def run(self, args: argparse.Namespace) -> None:
        sys.exit(_info_scripts(
            self.session, self.session.maybe[PluginRegistryComponent](),
            list(getattr(args, "names", None) or [])))


@ScriptsCommandNode.register("run", permissions=CLI_PERMISSIONS,
                             help="执行脚本（其后的参数原样转交脚本）")
class ScriptsRunCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("name", metavar="[NS:]NAME", help="目标脚本名")
        parser.add_argument("argv", nargs=argparse.REMAINDER,
                            metavar="ARGS",
                            help="原样转交脚本；首个 -- 之后不再解析保留参数")

    def run(self, args: argparse.Namespace) -> None:
        sys.exit(_run_script(self.session, self._token, args))


__all__ = ["ScriptsCommandNode", "ScriptsInfoCommandNode",
           "ScriptsListCommandNode", "ScriptsRunCommandNode", "_script_argv"]
