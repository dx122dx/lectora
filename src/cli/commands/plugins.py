# -*- coding: utf-8 -*-
"""plugins 子命令（只读诊断）。"""
from __future__ import annotations

import argparse
import sys

from ...core.config import AppConfig
from ...core.console import console, err_console, get_logger


def cmd_plugins(args: argparse.Namespace, config: AppConfig) -> None:
    """查看插件状态（不 import 插件代码、不询问信任）。"""
    from ...plugin.loader import discover_plugins

    log = get_logger("cli.plugins")
    log.debug("cmd_plugins dir=%s want=%r check=%s",
              config.plugins_dir, getattr(args, "name", None),
              bool(getattr(args, "check", False)))

    infos = discover_plugins(config)
    log.debug("discover_plugins → %d 个", len(infos))

    want = getattr(args, "name", None)
    if want:
        infos = [i for i in infos if i.name == want]
        if not infos:
            err_console.print(f"[red]未找到插件：{want}[/red]")
            sys.exit(1)

    if args.check:
        bad = 0
        for info in infos:
            if info.parse_error:
                err_console.print(
                    f"[red]{info.name}  解析失败：{info.parse_error}[/red]")
                bad += 1
            elif info.deps_missing:
                err_console.print(
                    f"[yellow]{info.name}  缺依赖："
                    f"{'; '.join(info.deps_missing)}[/yellow]")
                bad += 1
            else:
                console.print(f"[green]{info.name}  OK[/green]")
        sys.exit(1 if bad else 0)

    if not infos:
        console.print(f"[dim]插件目录：{config.plugins_dir}（空）[/dim]")
        return

    if want is None:
        console.print(f"[bold]插件目录：{config.plugins_dir}"
                      f"（{len(infos)} 个）[/bold]")

    for info in infos:
        manifest = info.manifest
        if manifest is not None:
            console.print(f"[cyan]▸ {info.name}[/cyan]  v{manifest.version}")
        else:
            console.print(f"[cyan]▸ {info.name}[/cyan]")

        if info.parse_error:
            console.print(
                f"  [red]状态    : 解析失败 — {info.parse_error}[/red]")
            continue

        if not info.enabled:
            trust_s = "[yellow]已禁用[/yellow]"
        elif info.trusted:
            trust_s = "[green]已信任[/green]"
        else:
            trust_s = "[yellow]未信任（首次使用将询问）[/yellow]"

        deps = ("[green]OK[/green]" if not info.deps_missing
                else "[red]缺失：" + "; ".join(info.deps_missing) + "[/red]")
        console.print(f"  状态    : {trust_s}，依赖 {deps}")

        if info.digest:
            console.print(f"  指纹    : [dim]{info.digest}[/dim]",
                          soft_wrap=True)

        if info.root is not None:
            console.print(f"  路径    : [dim]{info.root.display_path()}[/dim]")
        else:
            log.debug("插件 %s 无 root 对象", info.name)

        if manifest is None:
            log.debug("插件 %s manifest 缺失，跳过剩余展示", info.name)
            continue

        if manifest.description:
            console.print(f"  描述    : {manifest.description}")
        mods = ", ".join(manifest.modules) or "（无）"
        res = ", ".join(
            [*manifest.sources, *manifest.export_configs]) or "（无）"
        console.print(f"  声明模块: {mods}")
        console.print(f"  声明资源: {res}")


__all__ = ["cmd_plugins"]