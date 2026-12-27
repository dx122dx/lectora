# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""plugins 命令节点：只读诊断 + 信任管理 + 插件配置。

形态：``plugins list | info NAME… | check [NAME…] | trust NAME… |
untrust NAME… | config …``。

发现与信任表都走 ``session.get[PluginViewComponent]()``（``plugin.view.PluginView``），全程
不 import 插件代码、不询问信任 —— 显式执行 ``plugins trust`` 即为确认。插件
配置同理：只读写 ``data/plugins/<id>/config.json``，不加载插件代码。

``NAME`` **只会按插件 id 解析**（``plugin.json`` 的 ``id``：命名空间 / 唯一身份）。
目录名只是文件夹名，与身份无关，不能当别名 —— 否则同一插件会有两个"名字"。
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, cast

from rich.console import Console

from lectora.components.config import ConfigError
from lectora.components.contribution.component import ContributionsComponent
from lectora.components.contribution.registry import Contributions
from lectora.components.paths.component import PathsComponent
from lectora.components.pipeline.overrides import parse_scalar
from lectora.components.plugin.declarations import summarize
from lectora.components.plugin.settings import PluginSettingsStore
from lectora.components.plugin.component import PluginViewComponent
from lectora.components.plugin.view import PluginInfo, PluginView
from lectora.utils.console import (console, err_console, get_logger,
                                   tree_marker)
from lectora.utils.dotkeys import dot_get, dot_set, dot_unset
from lectora.utils.sentinels import MISSING

from ..api import Cli
from ..errors import fail
from ..exit import Exit
from ..node import CommandNodeBase
from ..render import emit, emit_sections, table

if TYPE_CHECKING:
    from lectora.components.config import AppConfig


def _trust_key(info: PluginInfo) -> str:
    """信任表的键 = 视图的查找键（``manifest.id``）。

    目录名（``info.id`` 解析失败时的回落值）与 manifest 里的 id 可以不同，而
    ``PluginView.is_trusted`` 是唯一的判定入口 —— 键写错了就永远读不回来
    （表现为"信任了但每次都还问"）。
    """
    return info.manifest.id if info.manifest is not None else info.id


def _display(info: PluginInfo, out: Optional[Console] = None,
             *, contributions: Optional[Contributions] = None) -> None:
    """打印单个插件的详情（info / trust 共用）：名称做标题、标识单独一行。"""
    c = out or console
    manifest = info.manifest
    head = f"[cyan]{tree_marker()} {info.display_name}[/cyan]"
    if manifest is not None:
        c.print(f"{head}  v{manifest.version}")
        c.print(f"  标识    : {manifest.id}")
    else:
        c.print(head)

    if info.error:
        label = "id 冲突" if info.conflict else "解析失败"
        c.print(f"  状态    : [red]{label} — {info.error}[/red]")
        return

    if not info.enabled:
        trust_s = "[yellow]已禁用[/yellow]"
    elif info.builtin:
        trust_s = "[green]内置插件[/green]"
    elif info.trusted:
        trust_s = "[green]已信任[/green]"
    else:
        trust_s = "[yellow]未信任（首次使用将询问）[/yellow]"

    missing = list(info.deps_missing) + list(info.requires_missing)
    deps = ("[green]OK[/green]" if not missing
            else "[red]缺失：" + "; ".join(missing) + "[/red]")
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
    decls = summarize(manifest.provides, contributions=contributions)
    if not decls:
        c.print("  声明    : （无）")
    for label, items in decls:
        c.print(f"  声明{label}: {', '.join(items)}")
    if manifest.requires:
        req = "、".join(f"{pid} {spec}".strip()
                        for pid, spec in manifest.requires.items())
        c.print(f"  需要    : {req}")


def _display_text(info: PluginInfo,
                  *, contributions: Optional[Contributions] = None) -> str:
    buf = io.StringIO()
    _display(info, Console(file=buf, width=None, soft_wrap=False,
                           force_terminal=False, color_system=None),
             contributions=contributions)
    return buf.getvalue()


def _status(info: PluginInfo) -> str:
    if info.error:
        return "id 冲突" if info.conflict else "解析失败"
    if not info.enabled:
        return "已禁用"
    if info.builtin:
        return "内置"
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


def _check_targets(targets: list[PluginInfo]) -> int:
    """依赖 / 解析检查：0 = 全 OK，5 = 有缺失。"""
    bad = 0
    for info in targets:
        missing = list(info.deps_missing) + list(info.requires_missing)
        if info.error:
            err_console.print(
                f"[red]{info.id}  不可用：{info.error}[/red]")
            bad += 1
        elif missing:
            err_console.print(
                f"[yellow]{info.id}  依赖不可用："
                f"{'; '.join(missing)}[/yellow]")
            bad += 1
        else:
            console.print(f"[green]{info.id}  OK[/green]")
    return int(Exit.DEPENDENCY) if bad else int(Exit.OK)


def _trust_targets(view: PluginView, targets: list[PluginInfo],
                   *, contributions: Optional[Contributions] = None) -> int:
    """信任指定插件：0 = 全部写入，6 = 部分，5 = 全部不可用。"""
    changed = False
    bad = 0
    for info in targets:
        # 解析失败 / 加载不出 manifest 的插件**不写记录**：写进去也没法用，
        # 只会留下一条下次加载还得再解释一遍的脏记录。
        if info.error or info.root is None or info.manifest is None:
            err_console.print(
                f"[red]无法信任 {info.id}："
                f"{info.error or '解析/加载失败'}[/red]")
            bad += 1
            continue
        # 写记录前先把插件信息完整摆出来：
        # 这一步是用户的确认动作，不该只留一行"已信任"。
        _display(info, contributions=contributions)
        view.mark_trusted(info)
        changed = True
        console.print(
            f"[green]已信任 {info.id}[/green]  "
            f"[dim]指纹 {info.digest}[/dim]")
    if not bad:
        return int(Exit.OK)
    return int(Exit.PARTIAL if changed else Exit.DEPENDENCY)


def _untrust_targets(view: PluginView, names: list[str],
                 targets: list[PluginInfo]) -> int:
    """取消信任，返回退出码（0 = 有记录被撤或本就不在表中）。"""
    # 键一律是插件 id —— 与视图的 is_trusted 同一处口径（表里存的就是它）。
    # 只认 id 就不能再"目录名与 id 两边都撤"：那等于承认两个名字都能指同一个插件。
    keys = {_trust_key(info) for info in targets} or set(names)

    removed = view.untrust(keys)
    for key in removed:
        console.print(f"[green]已取消信任 {key}[/green]")
    if not removed:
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


def _config_get(store: PluginSettingsStore, info: PluginInfo,
                key: Optional[str]) -> int:
    data = store.load(info.id, with_overrides=False)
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


def _config_set(store: PluginSettingsStore, info: PluginInfo,
                item: str) -> int:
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
    data = store.load(info.id, with_overrides=False)
    dot_set(data, key, value)
    path = store.save(info.id, data)
    console.print(f"[green]已写入 {info.id}：{key} = {value!r}[/green]")
    console.print(f"[dim]{path}[/dim]")
    _hint_user_params(info, key)
    return 0


def _config_unset(store: PluginSettingsStore, info: PluginInfo,
                  key: str) -> int:
    data = store.load(info.id, with_overrides=False)
    if not dot_unset(data, key):
        console.print(f"[yellow]未设置：{info.id}.{key}[/yellow]")
        return 0
    path = store.save(info.id, data)
    console.print(f"[green]已删除 {info.id}：{key}[/green]")
    console.print(f"[dim]{path}[/dim]")
    return 0


@Cli.register("plugins", help="查看 / 管理插件（诊断 + 信任 + 配置）",
              description="只读诊断 + 信任表 + 插件配置；不加载插件代码。")
class PluginsCommandNode(CommandNodeBase):
    dest = "plugins_cmd"
    exit_hints = ("0 成功 · 2 用法 · 3 配置 · 4 插件不存在 · "
                  "5 依赖/加载 · 6 部分 · 130 中断")

    def find(self, args: argparse.Namespace
             ) -> tuple[list[PluginInfo], list[str]]:
        """按 NAME 解析目标插件，未命中的打印一行（由调用方决定是否终止）。"""
        names = list(getattr(args, "names", None) or [])
        targets, missing = self.session.get[PluginViewComponent]().find(names)
        for m in missing:
            err_console.print(f"[red]未找到插件：{m}[/red]")
        return targets, missing


@PluginsCommandNode.register("list", help="列出全部插件（不接受 NAME）")
class PluginsListCommandNode(CommandNodeBase):
    def run(self, args: argparse.Namespace) -> None:
        session = self.session
        code_dir = session.get[PathsComponent]().plugin_code_dir
        targets, missing = cast(PluginsCommandNode, self.parent).find(args)
        if missing:
            sys.exit(int(Exit.NOT_FOUND))
        if not targets:
            console.print(f"[dim]插件目录：{code_dir}（空）[/dim]")
            return
        builtin_n = sum(1 for info in targets if info.builtin)
        suffix = f"，其中内置 {builtin_n} 个" if builtin_n else ""
        console.print(f"[bold]插件目录：{code_dir}"
                      f"（{len(targets)} 个{suffix}）[/bold]")
        emit(_list_table(targets))


@PluginsCommandNode.register("info", help="显示插件详情（省略 NAME = 全部）")
class PluginsInfoCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("names", nargs="*", default=[], metavar="NAME",
                            help="目标插件名（可多个）；省略 = 全部")

    def run(self, args: argparse.Namespace) -> None:
        session = self.session
        code_dir = session.get[PathsComponent]().plugin_code_dir
        targets, missing = cast(PluginsCommandNode, self.parent).find(args)
        if missing:
            sys.exit(int(Exit.NOT_FOUND))
        if not targets:
            console.print(f"[dim]插件目录：{code_dir}（空）[/dim]")
            return
        contributions = session.get[ContributionsComponent]()
        if len(targets) == 1:
            _display(targets[0], contributions=contributions)
            return
        sections = [(f"{info.id} — {info.display_name}",
                     _display_text(info, contributions=contributions))
                    for info in targets]
        emit_sections(
            "插件详情", sections,
            toc_hint=lambda _name, i: f"main.py plugins info {targets[i - 1].id}")


@PluginsCommandNode.register(
    "check", help="只做依赖检查（不执行插件代码）；有缺失时退出码 5")
class PluginsCheckCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("names", nargs="*", default=[], metavar="NAME",
                            help="目标插件名（可多个）；省略 = 全部")

    def run(self, args: argparse.Namespace) -> None:
        targets, _missing = cast(PluginsCommandNode, self.parent).find(args)
        sys.exit(_check_targets(targets))


@PluginsCommandNode.register("trust", help="信任指定插件（写入信任表，需能解析）")
class PluginsTrustCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("names", nargs="+", metavar="NAME",
                            help="目标插件名（可多个）")

    def run(self, args: argparse.Namespace) -> None:
        view = self.session.get[PluginViewComponent]()
        targets, missing = cast(PluginsCommandNode, self.parent).find(args)
        if missing:
            sys.exit(int(Exit.NOT_FOUND))
        contributions = self.session.get[ContributionsComponent]()
        sys.exit(_trust_targets(view, targets, contributions=contributions))


@PluginsCommandNode.register("untrust", help="取消对指定插件的信任")
class PluginsUntrustCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("names", nargs="+", metavar="NAME",
                            help="目标插件名（可多个）")

    def run(self, args: argparse.Namespace) -> None:
        view = self.session.get[PluginViewComponent]()
        names = list(getattr(args, "names", None) or [])
        targets, missing = cast(PluginsCommandNode, self.parent).find(args)
        if missing:
            sys.exit(int(Exit.NOT_FOUND))
        sys.exit(_untrust_targets(view, names, targets))


@PluginsCommandNode.register(
    "config", help="查看 / 修改插件配置（data/plugins/<ns>/config.json）")
class PluginsConfigCommandNode(CommandNodeBase):
    dest = "config_cmd"
    default_child = "list"
    sub_metavar = "ACTION"

    def target(self, args: argparse.Namespace
               ) -> tuple[PluginSettingsStore, PluginInfo]:
        """按 ``--ns`` 定位插件配置；省略规则与 ``plugins config`` 一致。"""
        view = self.session.get[PluginViewComponent]()
        ns = str(getattr(args, "ns", "") or "").strip()
        info = next((i for i in view.infos() if i.id == ns), None)
        if info is None:
            fail(Exit.NOT_FOUND, f"未找到插件：{ns}")
        get_logger("cli.plugins").debug("plugins config ns=%s", ns)
        return view.settings, info


@PluginsConfigCommandNode.register("list", help="列出全部插件与已配置的键")
class PluginsConfigListCommandNode(CommandNodeBase):
    def run(self, args: argparse.Namespace) -> None:
        session = self.session
        view = session.get[PluginViewComponent]()
        store = view.settings
        code_dir = session.get[PathsComponent]().plugin_code_dir
        infos = view.infos()
        if not infos:
            console.print(f"[dim]插件目录：{code_dir}（无插件）[/dim]")
            return
        console.print(f"[bold]插件配置（{store.root}）[/bold]")
        for info in infos:
            path = store.settings_path(info.id)
            keys = ", ".join(sorted(store.load(info.id,
                                               with_overrides=False))) \
                or "（空）"
            mark = "" if path.is_file() else "[dim]（未创建）[/dim]"
            console.print(f"  [cyan]{info.id}[/cyan]  {keys}  {mark}")


@PluginsConfigCommandNode.register("get", help="读配置（整份，或某个 dot 键）")
class PluginsConfigGetCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("ns", metavar="NS", help="插件命名空间")
        parser.add_argument("key", nargs="?", default=None, metavar="KEY",
                            help="dot 键（省略 = 整份）")

    def run(self, args: argparse.Namespace) -> None:
        store, info = cast(PluginsConfigCommandNode, self.parent).target(args)
        try:
            sys.exit(_config_get(store, info, getattr(args, "key", None)))
        except ConfigError as e:
            err_console.print(f"[red]插件配置错误：{e}[/red]")
            sys.exit(int(Exit.CONFIG))
        except ValueError as e:
            err_console.print(f"[red]{e}[/red]")
            sys.exit(int(Exit.USAGE))


@PluginsConfigCommandNode.register(
    "set", help="写配置（值按标量解析：true/整数/浮点/串）")
class PluginsConfigSetCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("ns", metavar="NS", help="插件命名空间")
        parser.add_argument("item", metavar="KEY=VALUE")

    def run(self, args: argparse.Namespace) -> None:
        store, info = cast(PluginsConfigCommandNode, self.parent).target(args)
        try:
            sys.exit(_config_set(store, info,
                                 str(getattr(args, "item", "") or "")))
        except ConfigError as e:
            err_console.print(f"[red]插件配置错误：{e}[/red]")
            sys.exit(int(Exit.CONFIG))
        except ValueError as e:
            err_console.print(f"[red]{e}[/red]")
            sys.exit(int(Exit.USAGE))


@PluginsConfigCommandNode.register("unset", help="删除配置项（dot 键）")
class PluginsConfigUnsetCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("ns", metavar="NS", help="插件命名空间")
        parser.add_argument("key", metavar="KEY")

    def run(self, args: argparse.Namespace) -> None:
        store, info = cast(PluginsConfigCommandNode, self.parent).target(args)
        try:
            sys.exit(_config_unset(store, info,
                                   str(getattr(args, "key", "") or "")))
        except ConfigError as e:
            err_console.print(f"[red]插件配置错误：{e}[/red]")
            sys.exit(int(Exit.CONFIG))
        except ValueError as e:
            err_console.print(f"[red]{e}[/red]")
            sys.exit(int(Exit.USAGE))


__all__ = ["PluginsCommandNode", "PluginsConfigCommandNode",
           "PluginsConfigGetCommandNode", "PluginsConfigListCommandNode",
           "PluginsConfigSetCommandNode", "PluginsConfigUnsetCommandNode",
           "PluginsCheckCommandNode", "PluginsInfoCommandNode",
           "PluginsListCommandNode", "PluginsTrustCommandNode",
           "PluginsUntrustCommandNode"]
