# -*- coding: utf-8 -*-
"""scripts 子命令：``list``（列表）/ ``info``（详情）/ ``run``（执行）。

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
from typing import Optional

from lectora.utils.console import console, err_console, get_logger
from lectora.utils.identifier import IdentifierError
from lectora.core.session import Session
from lectora.components.plugin.contribution import (KIND_SCRIPT, Contribution,
                                    ContributionRegistry)
from lectora.components.plugin.registry import PluginRegistry
from lectora.components.plugin.script import PluginScript, ScriptContext, derive_script_token
from lectora.components.plugin.settings import load_settings
from lectora.components.security import TokenLike
from lectora.components.task import Task
from .._exit import Exit
from .._render import emit_sections

_log = get_logger("cli.scripts")


# --------------------------------------------------------------------------- #
# 取表 / 提示
# --------------------------------------------------------------------------- #

def _contributions(
        registry: Optional[PluginRegistry],
) -> Optional[ContributionRegistry]:
    """当前贡献登记表；插件被禁用 → ``None``。"""
    return registry.contributions if registry is not None else None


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


def _resolve_script(table: ContributionRegistry,
                    name: str) -> Optional[Contribution]:
    """按 ``ns:bare`` / 裸名解析脚本（裸名走内置优先 + 插件唯一匹配）。"""
    try:
        return table.resolve(KIND_SCRIPT, name)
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
        # 生产路径下 extract_reserved 已把首个裸 ``--`` 之后的 token 摘走，这里
        # 本不该出现分隔符；出现了说明调用方绕过了 _main.py 的注入 —— 兜掉它
        # （脚本要字面量 ``--`` 时尾段是 ``["--"]``，走的是下面那条分支）。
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

def _cmd_list(registry: Optional[PluginRegistry]) -> int:
    table = _contributions(registry)
    if table is None:
        _disabled_hint()
        return 0
    items = table.list(KIND_SCRIPT)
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
    console.print(f"[cyan]▸ {c.display_name}[/cyan]")
    console.print(_info_text(c))


def _cmd_info(registry: Optional[PluginRegistry],
              names: list[str]) -> int:
    table = _contributions(registry)
    if table is None:
        _disabled_hint()
        return int(Exit.DEPENDENCY)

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
        picked = table.list(KIND_SCRIPT)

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

def _cmd_run(session: Session, token: TokenLike | None) -> int:
    args = session.args
    config = session.config
    registry = session.maybe("plugin_registry")
    table = _contributions(registry)
    if table is None:
        _disabled_hint()
        return int(Exit.DEPENDENCY)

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

    # 由入口授予的管理身份派生**最小权限**凭证：脚本能碰到的资源 = 它在
    # uri_permissions 里声明的那几条。
    script_token = derive_script_token(token, ns, script)
    if script_token is None:
        err_console.print(
            f"[red]无法为 {contrib.qualified_name} 派生凭证："
            f"缺少可用的管理身份[/red]")
        return int(Exit.DENIED)

    mgr = session.tasks
    task = mgr.create("script", contrib.qualified_name,
                      title=f"脚本 {contrib.qualified_name}",
                      token=token, render=True)
    task.adopt_token(script_token)   # 收尾统一 revoke（保留 script/<ns> 分区）

    from lectora.facade import Facade

    box: dict = {}

    def _run(t: Task) -> None:
        ctx = ScriptContext(
            reader=Facade(script_token, registry=session.uri_registry),
            ident=contrib.ident,
            settings=load_settings(session.paths.data_dir, ns),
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


# --------------------------------------------------------------------------- #
# 分派
# --------------------------------------------------------------------------- #

def cmd_scripts(session: Session, token: TokenLike | None) -> None:
    """按子命令分派：``list`` / ``info`` / ``run``。

    ``run`` 的退出码 = 脚本返回的退出码（便于串联）；``list`` / ``info`` 的退出
    码只表达"查到了没有 / 参数对不对"。
    """
    args = session.args
    action = str(getattr(args, "scripts_cmd", "") or "")
    _log.debug("cmd_scripts action=%s", action)
    registry = session.maybe("plugin_registry")
    if action == "list":
        sys.exit(_cmd_list(registry))
    if action == "info":
        sys.exit(_cmd_info(registry, list(getattr(args, "names", None) or [])))
    if action == "run":
        sys.exit(_cmd_run(session, token))
    err_console.print(f"[red]未知 scripts 动作：{action}[/red]")
    sys.exit(int(Exit.USAGE))


__all__ = ["cmd_scripts"]
