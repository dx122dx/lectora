# -*- coding: utf-8 -*-
"""plugins 子命令：只读诊断 + 信任管理 + 插件配置（子命令式）。

形态：``plugins list | info NAME… | check [NAME…] | trust NAME… |
untrust NAME… | config …``——不再使用 ``--list/--info/…`` 选项，也不做
首位词特判（见 ``cli/_parser.py`` 的注册）。

信任表读写复用 ``plugin.loader`` / ``plugin.trust`` 的既有入口（路径与
loader 的查找键都取自那里），全程不 import 插件代码、不询问信任 ——
显式执行 ``plugins trust`` 即为确认。插件配置同理：只读写
``data/plugins/<ns>.json``，不加载插件代码。
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional

from ...core.config import AppConfig, ConfigError
from ...core.console import console, err_console, get_logger
from ...pipeline.overrides import parse_scalar
from ...plugin.kinds import summarize
from ...plugin.loader import PluginInfo, _trusted_path, discover_plugins
from ...plugin.settings import load_settings, save_settings, settings_path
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
    decls = summarize(manifest.declarations)
    if not decls:
        console.print("  声明    : （无）")
    for label, items in decls:
        console.print(f"  声明{label}: {', '.join(items)}")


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


# --------------------------------------------------------------------------- #
# config：data/plugins/<ns>.json
# --------------------------------------------------------------------------- #

_MISSING = object()


def _dot_parts(key: str) -> list[str]:
    parts = [p.strip() for p in str(key or "").split(".") if p.strip()]
    if not parts:
        raise ValueError(f"键为空：{key!r}")
    return parts


def _dot_get(data: dict[str, Any], key: str) -> Any:
    cur: Any = data
    for p in _dot_parts(key):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return _MISSING
    return cur


def _dot_set(data: dict[str, Any], key: str, value: Any) -> None:
    cur = data
    parts = _dot_parts(key)
    for p in parts[:-1]:
        nxt = cur.get(p)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[p] = nxt
        cur = nxt
    cur[parts[-1]] = value


def _dot_unset(data: dict[str, Any], key: str) -> bool:
    cur: Any = data
    parts = _dot_parts(key)
    for p in parts[:-1]:
        if not isinstance(cur, dict) or p not in cur:
            return False
        cur = cur[p]
    if isinstance(cur, dict) and parts[-1] in cur:
        del cur[parts[-1]]
        return True
    return False


def _hint_user_params(info: PluginInfo, key: str) -> None:
    """插件（可选）声明过 ``user_params`` 时，键不在其中只提示、不阻塞。"""
    manifest = info.manifest
    declared = list(manifest.user_params) if manifest is not None else []
    if not declared:
        return
    head = key.split(".", 1)[0]
    if head in declared:
        return
    console.print(
        f"[yellow]提示：{head!r} 不在插件声明的可配置项中"
        f"（{', '.join(declared)}）[/yellow]")


def _cmd_config(config: AppConfig, infos: list[PluginInfo],
                args: argparse.Namespace) -> int:
    """``plugins config [list] | get | set | unset``。"""
    action = str(getattr(args, "config_cmd", None) or "list")

    if action == "list":
        if not infos:
            console.print(f"[dim]插件目录：{config.plugins_dir}（无插件）[/dim]")
            return 0
        console.print(f"[bold]插件配置（{config.data_dir / 'plugins'}）[/bold]")
        for info in infos:
            path = settings_path(config.data_dir, info.name)
            keys = ", ".join(sorted(load_settings(config.data_dir,
                                                  info.name))) or "（空）"
            mark = "" if path.is_file() else "[dim]（未创建）[/dim]"
            console.print(f"  [cyan]{info.name}[/cyan]  {keys}  {mark}")
        return 0

    ns = str(getattr(args, "ns", "") or "").strip()
    info = next((i for i in infos if i.name == ns), None)
    if info is None:
        err_console.print(f"[red]未找到插件：{ns}[/red]")
        return 1

    try:
        if action == "get":
            return _config_get(config, info, getattr(args, "key", None))
        if action == "set":
            return _config_set(config, info,
                               str(getattr(args, "item", "") or ""))
        if action == "unset":
            return _config_unset(config, info,
                                 str(getattr(args, "key", "") or ""))
    except ConfigError as e:
        err_console.print(f"[red]插件配置错误：{e}[/red]")
        return 1
    except ValueError as e:
        err_console.print(f"[red]{e}[/red]")
        return 2
    err_console.print(f"[red]未知 config 动作：{action}[/red]")
    return 2


def _config_get(config: AppConfig, info: PluginInfo,
                key: Optional[str]) -> int:
    data = load_settings(config.data_dir, info.name)
    if key:
        value = _dot_get(data, key)
        if value is _MISSING:
            err_console.print(f"[red]未设置：{info.name}.{key}[/red]")
            return 1
        if isinstance(value, (dict, list)):
            console.print(json.dumps(value, ensure_ascii=False, indent=2))
        else:
            console.print(str(value))
        return 0
    console.print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def _config_set(config: AppConfig, info: PluginInfo, item: str) -> int:
    key, sep, raw = item.partition("=")
    if not sep:
        err_console.print("[red]set 需要 KEY=VALUE[/red]")
        return 2
    key = key.strip()
    if not key:
        err_console.print("[red]KEY 不能为空[/red]")
        return 2

    value = parse_scalar(raw)
    data = load_settings(config.data_dir, info.name)
    _dot_set(data, key, value)
    path = save_settings(config.data_dir, info.name, data)
    console.print(f"[green]已写入 {info.name}：{key} = {value!r}[/green]")
    console.print(f"[dim]{path}[/dim]")
    _hint_user_params(info, key)
    return 0


def _config_unset(config: AppConfig, info: PluginInfo, key: str) -> int:
    data = load_settings(config.data_dir, info.name)
    if not _dot_unset(data, key):
        console.print(f"[yellow]未设置：{info.name}.{key}[/yellow]")
        return 0
    path = save_settings(config.data_dir, info.name, data)
    console.print(f"[green]已删除 {info.name}：{key}[/green]")
    console.print(f"[dim]{path}[/dim]")
    return 0


def cmd_plugins(args: argparse.Namespace, config: AppConfig) -> None:
    """按子命令分派：list / info / check / trust / untrust / config。"""
    log = get_logger("cli.plugins")
    infos = discover_plugins(config)
    action = str(getattr(args, "plugins_cmd", "") or "")
    names = list(getattr(args, "names", None) or [])
    log.debug("plugins action=%s names=%r", action, names)

    if action == "config":
        sys.exit(_cmd_config(config, infos, args))

    targets, missing = _filter(infos, names)
    for m in missing:
        err_console.print(f"[red]未找到插件：{m}[/red]")

    if action == "check":
        sys.exit(_cmd_check(targets))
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
