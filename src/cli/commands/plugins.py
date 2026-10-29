# -*- coding: utf-8 -*-
"""plugins 子命令：只读诊断 + 信任管理 + 插件配置（子命令式）。

形态：``plugins list | info NAME… | check [NAME…] | trust NAME… |
untrust NAME… | config …``——不再使用 ``--list/--info/…`` 选项，也不做
首位词特判（见 ``cli/_parser.py`` 的注册）。

信任表读写复用 ``plugin.loader`` / ``plugin.trust`` 的既有入口（路径与
loader 的查找键都取自那里），全程不 import 插件代码、不询问信任 ——
显式执行 ``plugins trust`` 即为确认。插件配置同理：只读写
``data/plugins/<id>/config.json``，不加载插件代码。

``NAME`` **只会按插件 id 解析**（``plugin.json`` 的 ``id``：命名空间 / 唯一身份）。
目录名只是文件夹名，与身份无关，不能当别名 —— 否则同一插件会有两个"名字"。
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from typing import Any, Optional

from rich.console import Console
from rich.markup import escape

from ...core.config import AppConfig, ConfigError
from ...core.console import console, err_console, get_logger
from ...core.session import Session
from ...pipeline.overrides import parse_scalar
from ...plugin.kinds import summarize
from ...plugin.loader import PluginInfo, _trusted_path, discover_plugins
from ...plugin.manifest import PluginManifest
from ...plugin.settings import (dot_get, dot_set, dot_unset,
                                load_settings, save_settings, settings_path)
from ...plugin.trust import load_trusted, make_trusted_entry, save_trusted
from ...sandbox import BOUNDARY_NOTICE
from ...sandbox.requires import merge_trees, render_tree
from ...sentinels import MISSING
from .._exit import Exit
from .._render import emit, emit_sections, table


def _filter(infos: list[PluginInfo],
            names: list[str]) -> tuple[list[PluginInfo], list[str]]:
    """按 names 过滤；返回 (命中列表, 未找到名列表)。

    handle **只认插件 id**（``plugin.json`` 的 ``id``）：目录名只是文件夹名，
    与身份无关 —— 拿目录名当别名会让同一插件有两个"名字"，身份就不唯一了。
    想按目录名找，用 ``plugins list`` 看它对应的 id。
    """
    if not names:
        return list(infos), []
    by_id = {i.id: i for i in infos}
    out: list[PluginInfo] = []
    missing: list[str] = []
    for n in names:
        info = by_id.get(n)
        if info is None:
            missing.append(n)
        else:
            out.append(info)
    return out, missing


def _trust_key(info: PluginInfo) -> str:
    """信任表的键 = loader 的查找键（``manifest.id``）。

    目录名（``info.id``）与 manifest 里的 name 可以不同，而
    ``is_trusted(manifest.id, …)`` 是 loader 唯一的判定入口 —— 键写错了
    就永远读不回来（表现为"信任了但每次都还问"）。
    """
    return info.manifest.id if info.manifest is not None else info.id


def _sandbox_lines(manifest: PluginManifest,
                   proxied: Optional[dict[str, Any]]) -> list[str]:
    """沙箱分组：申请树、与用户配置合并后的放宽项、能力边界说明。"""
    requires = manifest.sandbox_requires
    if not requires:
        return ["[dim]沙箱    : （无申请，只用默认名单）[/dim]",
                f"[dim]说明    : {BOUNDARY_NOTICE}[/dim]"]
    tree = render_tree(requires)
    out = [f"沙箱    : [yellow]{escape(tree[0])}[/yellow]"]
    for line in tree[1:]:
        out.append(f"          [yellow]{escape(line)}[/yellow]")
    try:
        _merged, notes = merge_trees(proxied or {}, requires)
    except ValueError as e:
        out.append(f"冲突    : [red]{escape(str(e))}[/red]")
    else:
        for note in notes:
            out.append(f"变化    : [yellow]{escape(note)}[/yellow]")
    out.append(f"[dim]说明    : {BOUNDARY_NOTICE}[/dim]")
    return out


def _display(info: PluginInfo, out: Optional[Console] = None,
             proxied: Optional[dict[str, Any]] = None) -> None:
    """打印单个插件的详情（info / trust 共用）：名称做标题、标识单独一行。"""
    c = out or console
    manifest = info.manifest
    head = f"[cyan]▸ {info.display_name}[/cyan]"
    if manifest is not None:
        c.print(f"{head}  v{manifest.version}")
        c.print(f"  标识    : {manifest.id}")
    else:
        c.print(head)

    if info.parse_error:
        c.print(f"  状态    : [red]解析失败 — {info.parse_error}[/red]")
        return

    if not info.enabled:
        trust_s = "[yellow]已禁用[/yellow]"
    elif info.trusted:
        trust_s = "[green]已信任[/green]"
    else:
        trust_s = "[yellow]未信任（首次使用将询问）[/yellow]"

    deps = ("[green]OK[/green]" if not info.deps_missing
            else "[red]缺失：" + "; ".join(info.deps_missing) + "[/red]")
    c.print(f"  状态    : {trust_s}，依赖 {deps}")

    if info.digest:
        c.print(f"  指纹    : [dim]{info.digest}[/dim]", soft_wrap=True)

    if info.root is not None:
        c.print(f"  路径    : [dim]{info.root.display_path()}[/dim]")
    else:
        get_logger("cli.plugins").debug("插件 %s 无 root 对象", info.id)

    if manifest is None:
        return

    if manifest.description:
        c.print(f"  描述    : {manifest.description}")
    decls = summarize(manifest.declarations)
    if not decls:
        c.print("  声明    : （无）")
    for label, items in decls:
        c.print(f"  声明{label}: {', '.join(items)}")
    for line in _sandbox_lines(manifest, proxied):
        c.print(f"  {line}")


def _status(info: PluginInfo) -> str:
    if info.parse_error:
        return "解析失败"
    if not info.enabled:
        return "已禁用"
    if info.deps_missing:
        return "缺依赖"
    return "已信任" if info.trusted else "未信任"


def _list_table(infos: list[PluginInfo]) -> Any:
    rows = [{
        "id": info.id,
        "name": info.display_name,
        "version": (info.manifest.version if info.manifest else "-"),
        "status": _status(info),
        "path": (info.root.display_path() if info.root else "-"),
    } for info in infos]
    return table(rows, [("id", "ID"), ("name", "名称"),
                        ("version", "版本"), ("status", "状态"),
                        ("path", "路径")])


def _cmd_check(targets: list[PluginInfo]) -> int:
    """依赖 / 解析检查：0 = 全 OK，5 = 有缺失。"""
    bad = 0
    for info in targets:
        if info.parse_error:
            err_console.print(
                f"[red]{info.id}  解析失败：{info.parse_error}[/red]")
            bad += 1
        elif info.deps_missing:
            err_console.print(
                f"[yellow]{info.id}  缺依赖："
                f"{'; '.join(info.deps_missing)}[/yellow]")
            bad += 1
        else:
            console.print(f"[green]{info.id}  OK[/green]")
    return int(Exit.DEPENDENCY) if bad else int(Exit.OK)


def _cmd_trust(config: AppConfig, targets: list[PluginInfo]) -> int:
    """信任指定插件：0 = 全部写入，6 = 部分，5 = 全部不可用。"""
    trusted_path = _trusted_path(config)
    table = load_trusted(trusted_path)
    proxied = config.snapshot.sandbox.proxied
    changed = False
    bad = 0
    for info in targets:
        # 解析失败 / 加载不出 manifest 的插件**不写记录**：写进去也没法用，
        # 只会留下一条下次加载还得再解释一遍的脏记录。
        if info.parse_error or info.root is None or info.manifest is None:
            err_console.print(
                f"[red]无法信任 {info.id}："
                f"{info.parse_error or '解析/加载失败'}[/red]")
            bad += 1
            continue
        # 写记录前先把插件信息（含沙箱申请与风险）完整摆出来：
        # 这一步是用户的确认动作，不该只留一行"已信任"。
        _display(info, proxied=proxied)
        table[_trust_key(info)] = make_trusted_entry(info.digest,
                                                     info.manifest.version)
        changed = True
        console.print(
            f"[green]已信任 {info.id}[/green]  "
            f"[dim]指纹 {info.digest}[/dim]")
    if changed:
        save_trusted(trusted_path, table)
    if not bad:
        return int(Exit.OK)
    return int(Exit.PARTIAL if changed else Exit.DEPENDENCY)


def _cmd_untrust(config: AppConfig, names: list[str],
                 targets: list[PluginInfo]) -> int:
    """取消信任，返回退出码（0 = 有记录被撤或本就不在表中）。"""
    trusted_path = _trusted_path(config)
    table = load_trusted(trusted_path)
    # 键一律是插件 id —— 与 loader 的 is_trusted 同一处口径（表里存的就是它）。
    # 只认 id 就不能再"目录名与 id 两边都撤"：那等于承认两个名字都能指同一个插件。
    keys = {info.id for info in targets} or set(names)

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
# config：data/plugins/<ns>/config.json
#
# 点分键（dot 键）与标量解析都在数据层（``plugin.settings`` / ``pipeline.overrides``）
# —— ``-cplugin:<ns>:<key>=<v>`` 覆盖用的是同一份语义。
# --------------------------------------------------------------------------- #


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
            console.print(f"[dim]插件目录：{config.snapshot.plugins}（无插件）[/dim]")
            return 0
        console.print(f"[bold]插件配置（{config.data_dir / 'plugins'}）[/bold]")
        for info in infos:
            path = settings_path(config.data_dir, info.id)
            keys = ", ".join(sorted(load_settings(config.data_dir, info.id,
                                                  with_overrides=False))) \
                or "（空）"
            mark = "" if path.is_file() else "[dim]（未创建）[/dim]"
            console.print(f"  [cyan]{info.id}[/cyan]  {keys}  {mark}")
        return 0

    ns = str(getattr(args, "ns", "") or "").strip()
    info = next((i for i in infos if i.id == ns), None)
    if info is None:
        err_console.print(f"[red]未找到插件：{ns}[/red]")
        return int(Exit.NOT_FOUND)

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
        return int(Exit.CONFIG)
    except ValueError as e:
        err_console.print(f"[red]{e}[/red]")
        return int(Exit.USAGE)
    err_console.print(f"[red]未知 config 动作：{action}[/red]")
    return int(Exit.USAGE)


def _config_get(config: AppConfig, info: PluginInfo,
                key: Optional[str]) -> int:
    data = load_settings(config.data_dir, info.id, with_overrides=False)
    if key:
        value = dot_get(data, key)
        if value is MISSING:
            err_console.print(f"[red]未设置：{info.id}.{key}[/red]")
            return int(Exit.NOT_FOUND)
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
    # 读**文件本身**（不带 -cplugin: 覆盖）：否则一次临时覆盖会被固化进盘
    data = load_settings(config.data_dir, info.id, with_overrides=False)
    dot_set(data, key, value)
    path = save_settings(config.data_dir, info.id, data)
    console.print(f"[green]已写入 {info.id}：{key} = {value!r}[/green]")
    console.print(f"[dim]{path}[/dim]")
    _hint_user_params(info, key)
    return 0


def _config_unset(config: AppConfig, info: PluginInfo, key: str) -> int:
    data = load_settings(config.data_dir, info.id, with_overrides=False)
    if not dot_unset(data, key):
        console.print(f"[yellow]未设置：{info.id}.{key}[/yellow]")
        return 0
    path = save_settings(config.data_dir, info.id, data)
    console.print(f"[green]已删除 {info.id}：{key}[/green]")
    console.print(f"[dim]{path}[/dim]")
    return 0


def cmd_plugins(session: Session) -> None:
    """按子命令分派：list / info / check / trust / untrust / config。"""
    args = session.args
    config = session.config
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
        sys.exit(int(Exit.NOT_FOUND))

    if action == "trust":
        sys.exit(_cmd_trust(config, targets))
    if action == "untrust":
        sys.exit(_cmd_untrust(config, names, targets))

    if not targets:
        console.print(f"[dim]插件目录：{config.snapshot.plugins}（空）[/dim]")
        return

    if action == "list":
        console.print(f"[bold]插件目录：{config.snapshot.plugins}"
                      f"（{len(targets)} 个）[/bold]")
        emit(_list_table(targets))
        return

    proxied = config.snapshot.sandbox.proxied

    if action == "info" and len(targets) == 1:
        _display(targets[0], proxied=proxied)
        return

    def _display_text(info: PluginInfo) -> str:
        buf = io.StringIO()
        _display(info, Console(file=buf, width=None, soft_wrap=False,
                               force_terminal=False, color_system=None),
                 proxied=proxied)
        return buf.getvalue()

    sections = [(f"{info.id} — {info.display_name}", _display_text(info))
                for info in targets]
    emit_sections(
        "插件详情", sections,
        toc_hint=lambda _name, i: f"main.py plugins info {targets[i - 1].id}")


__all__ = ["cmd_plugins"]
