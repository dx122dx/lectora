# -*- coding: utf-8 -*-
"""plugins 子命令：只读诊断 + 信任管理。

信任表读写复用 ``plugin.loader`` / ``plugin.trust`` 的既有入口（路径与
loader 的查找键都取自那里），全程不 import 插件代码、不询问信任 ——
显式执行 ``--trust`` 即为确认。
"""
from __future__ import annotations

import argparse
import sys

from ...core.config import AppConfig
from ...core.console import console, err_console, get_logger
from ...plugin.loader import PluginInfo, _trusted_path, discover_plugins
from ...plugin.trust import load_trusted, make_trusted_entry, save_trusted


def _filter(infos: list[PluginInfo],
            names: list[str]) -> tuple[list[PluginInfo], list[str]]:
    """按 names 过滤；返回 (命中列表, 未找到名列表)。"""
    if not names:
        return list(infos), []
    by_name = {i.name: i for i in infos}
    out: list[PluginInfo] = []
    missing: list[str] = []
    for n in names:
        info = by_name.get(n)
        if info is None:
            missing.append(n)
        else:
            out.append(info)
    return out, missing


def _trust_key(info: PluginInfo) -> str:
    """信任表的键 = loader 的查找键（``manifest.name``）。

    目录名（``info.name``）与 manifest 里的 name 可以不同，而
    ``is_trusted(manifest.name, …)`` 是 loader 唯一的判定入口 —— 键写错了
    就永远读不回来（表现为"信任了但每次都还问"）。
    """
    return info.manifest.name if info.manifest is not None else info.name


def _display(info: PluginInfo) -> None:
    """打印单个插件的详情（list / info 共用）。"""
    manifest = info.manifest
    if manifest is not None:
        console.print(f"[cyan]▸ {info.name}[/cyan]  v{manifest.version}")
    else:
        console.print(f"[cyan]▸ {info.name}[/cyan]")

    if info.parse_error:
        console.print(
            f"  状态    : [red]解析失败 — {info.parse_error}[/red]")
        return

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
        console.print(f"  指纹    : [dim]{info.digest}[/dim]", soft_wrap=True)

    if info.root is not None:
        console.print(f"  路径    : [dim]{info.root.display_path()}[/dim]")
    else:
        get_logger("cli.plugins").debug("插件 %s 无 root 对象", info.name)

    if manifest is None:
        return

    if manifest.description:
        console.print(f"  描述    : {manifest.description}")
    mods = ", ".join(manifest.modules) or "（无）"
    res = ", ".join(
        [*manifest.sources, *manifest.export_configs]) or "（无）"
    console.print(f"  声明模块: {mods}")
    console.print(f"  声明资源: {res}")


def _cmd_check(targets: list[PluginInfo]) -> int:
    """依赖 / 解析检查，返回退出码（0 = 全 OK，1 = 有缺失）。"""
    bad = 0
    for info in targets:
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
    return 1 if bad else 0


def _cmd_trust(config: AppConfig, targets: list[PluginInfo]) -> int:
    """信任指定插件，返回退出码（0 = 全部写入，1 = 有跳过）。"""
    trusted_path = _trusted_path(config)
    table = load_trusted(trusted_path)
    changed = False
    bad = 0
    for info in targets:
        # 解析失败 / 加载不出 manifest 的插件**不写记录**：写进去也没法用，
        # 只会留下一条下次加载还得再解释一遍的脏记录。
        if info.parse_error or info.root is None or info.manifest is None:
            err_console.print(
                f"[red]无法信任 {info.name}："
                f"{info.parse_error or '解析/加载失败'}[/red]")
            bad += 1
            continue
        table[_trust_key(info)] = make_trusted_entry(info.digest,
                                                     info.manifest.version)
        changed = True
        console.print(
            f"[green]已信任 {info.name}[/green]  "
            f"[dim]指纹 {info.digest}[/dim]")
    if changed:
        save_trusted(trusted_path, table)
    return 1 if bad else 0


def _cmd_untrust(config: AppConfig, names: list[str],
                 targets: list[PluginInfo]) -> int:
    """取消信任，返回退出码（0 = 有记录被撤或本就不在表中）。"""
    trusted_path = _trusted_path(config)
    table = load_trusted(trusted_path)
    # 用户给的是目录名，表里的键可能是 manifest.name：两边都撤。
    keys = set(names)
    for info in targets:
        keys.add(info.name)
        if info.manifest is not None:
            keys.add(info.manifest.name)

    hit = 0
    for key in sorted(keys):
        if key in table:
            del table[key]
            hit += 1
            console.print(f"[green]已取消信任 {key}[/green]")
    if hit:
        save_trusted(trusted_path, table)
    else:
        console.print("[yellow]这些插件本就不在信任表中[/yellow]")
    return 0


def cmd_plugins(args: argparse.Namespace, config: AppConfig) -> None:
    """查看 / 管理插件：--list / --info / --trust / --untrust / --check。"""
    log = get_logger("cli.plugins")
    infos = discover_plugins(config)
    log.debug("discover_plugins → %d 个", len(infos))

    names: list[str] = list(getattr(args, "names", None) or [])
    action: str = getattr(args, "action", "auto")
    if action == "auto":
        action = "info" if names else "list"
    check = bool(getattr(args, "check", False))
    log.debug("action=%s names=%r check=%s", action, names, check)

    # --check 优先：只做依赖 / 解析检查并按结果返回退出码
    if check:
        targets, missing = _filter(infos, names)
        for m in missing:
            err_console.print(f"[red]未找到插件：{m}[/red]")
        sys.exit(_cmd_check(targets))

    # 写操作必须点名：不给名字 = 不是"全部信任"的意思
    if action in ("trust", "untrust") and not names:
        err_console.print(f"[red]错误：--{action} 需要插件名[/red]")
        sys.exit(2)

    if action == "list" and names:
        err_console.print("[red]错误：--list 不接受 NAME 参数[/red]")
        sys.exit(2)

    targets, missing = _filter(infos, names)
    for m in missing:
        err_console.print(f"[red]未找到插件：{m}[/red]")
    if missing:
        sys.exit(1)

    if action == "trust":
        sys.exit(_cmd_trust(config, targets))
    if action == "untrust":
        sys.exit(_cmd_untrust(config, names, targets))

    if not targets:
        console.print(f"[dim]插件目录：{config.plugins_dir}（空）[/dim]")
        return

    if action == "list":
        console.print(f"[bold]插件目录：{config.plugins_dir}"
                      f"（{len(targets)} 个）[/bold]")
    for info in targets:
        _display(info)


__all__ = ["cmd_plugins"]
