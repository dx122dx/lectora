# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""contributions 命令节点：只读登记项 + 删除动态层条目。

写入口只有「用户直接改 ``data/plugins/<ns>/contributions.json``」；
``remove`` 也只走 ``get://contribution/dynamic/remove/...``，不在这里重写
overlay 逻辑。动态层读/删不需要加载插件代码。
"""
from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

from lectora.components.paths.component import PathsComponent
from lectora.components.plugin.contribution import ContributionView
from lectora.components.plugin.overlay import FILENAME, overlay_path
from lectora.components.plugin.settings import plugins_root
from lectora.components.security import TokenLike
from lectora.facade import Facade, FacadeError
from lectora.facade.contributions import ContributionsDomain
from lectora.utils.console import console, get_logger, tree_marker
from lectora.utils.identifier import Identifier

from ..api import Cli
from ..component import CLI_PERMISSIONS
from ..errors import fail, fail_from_facade
from ..exit import Exit
from ..node import CommandNodeBase
from ..render import HelpSection, emit, emit_sections, table

if TYPE_CHECKING:
    from lectora.components.config import AppConfig

_log = get_logger("cli.contributions")


def _contribs(token: TokenLike) -> ContributionsDomain:
    """登记项管理面（身份 = 本节点的管理 token）。"""
    return Facade(token).contributions


def _parse_ident(text: str) -> Identifier:
    try:
        ident = Identifier.parse(text)
    except ValueError as e:
        fail(Exit.USAGE, f"标识符非法：{text}（{e}）")
    if ident.is_bare:
        fail(Exit.USAGE, f"需要限定名 ns:name：{text}")
    return ident


def _detail_text(view: ContributionView) -> str:
    data = view["data"]
    data_s = json.dumps(data, ensure_ascii=False, indent=2) \
        if isinstance(data, (dict, list)) else str(data)
    lines = [
        f"类别    : {view['kind']}",
        f"标识    : {view['id']}",
        f"命名空间: {view['ns']}",
        f"名称    : {view['name'] or '（未命名）'}",
        f"描述    : {view['desc'] or ''}",
        f"来源    : {view['source']}",
        "数据    :",
        data_s,
    ]
    return "\n".join(lines)


def _list_views(token: TokenLike, layer: str, kind: str,
                ns: str) -> list[ContributionView]:
    try:
        views = _contribs(token).list(layer=layer, kind=kind)
    except FacadeError as e:
        fail_from_facade(e, what="读取贡献失败")
    if ns:
        views = [v for v in views if v["ns"] == ns]
    return list(views or [])


def _print_detail(view: ContributionView) -> None:
    console.print(f"[cyan]{tree_marker()} {view['name'] or view['id']}[/cyan]")
    console.print(_detail_text(view))


@Cli.register("contributions", help="查看 / 删除动态贡献",
              description="查看静态 / 动态贡献，或删除动态层条目。新增贡献请"
                          "直接编辑 data/plugins/<ns>/contributions.json。")
class ContributionsCommandNode(CommandNodeBase):
    dest = "contributions_cmd"
    exit_hints = "0 成功 · 2 用法 · 3 配置 · 4 目标不存在 · 7 鉴权 · 130 中断"
    help_blocks = (
        HelpSection("示例", "contributions-examples",
                    "  [cyan]main.py contributions list --kind source[/cyan]\n"
                    "  [cyan]main.py contributions info source sudugu:book[/cyan]\n"
                    "  [cyan]main.py contributions remove source sudugu:book[/cyan]\n"
                    "  [cyan]main.py contributions path[/cyan]"),
    )


@ContributionsCommandNode.register("list", permissions=CLI_PERMISSIONS,
                                   help="列出贡献（默认 all 层）")
class ContributionsListCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("--layer", choices=["all", "static", "dynamic"],
                            default="all", help="层（默认 all）")
        parser.add_argument("--kind", default="", metavar="KIND",
                            help="类别（source / format / ...）")
        parser.add_argument("--ns", default="", metavar="NS",
                            help="命名空间过滤")

    def run(self, args: argparse.Namespace) -> None:
        layer = str(getattr(args, "layer", "all") or "all")
        kind = str(getattr(args, "kind", "") or "")
        ns = str(getattr(args, "ns", "") or "")
        _log.debug("contributions list layer=%s kind=%s ns=%s", layer, kind, ns)
        views = _list_views(self._token, layer, kind, ns)
        if not views:
            console.print("[dim]（没有匹配的贡献）[/dim]")
            return
        rows = [{
            "kind": v["kind"],
            "id": v["id"],
            "name": v["name"] or "",
            "source": v["source"],
            "desc": v["desc"] or "",
        } for v in views]
        emit(table(rows, [("kind", "类别"), ("id", "标识"),
                          ("name", "名称"), ("source", "来源"),
                          ("desc", "描述")]))


@ContributionsCommandNode.register("info", permissions=CLI_PERMISSIONS,
                                   help="贡献详情（省略 = 全部）")
class ContributionsInfoCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("kind", nargs="?", default="", metavar="KIND")
        parser.add_argument("ident", nargs="?", default="", metavar="NS:NAME")
        parser.add_argument("--layer", choices=["all", "static", "dynamic"],
                            default="all", help="层（默认 all）")
        parser.add_argument("--ns", default="", metavar="NS",
                            help="命名空间过滤（不指定 ident 时）")

    def run(self, args: argparse.Namespace) -> None:
        layer = str(getattr(args, "layer", "all") or "all")
        kind = str(getattr(args, "kind", "") or "")
        ns = str(getattr(args, "ns", "") or "")
        ident_text = str(getattr(args, "ident", "") or "")
        _log.debug("contributions info kind=%s ident=%r layer=%s",
                   kind, ident_text, layer)

        if ident_text:
            if not kind:
                fail(Exit.USAGE, "info 指定标识时需要 KIND")
            ident = _parse_ident(ident_text)
            try:
                view = _contribs(self._token).info(
                    kind, ident.namespace, ident.name, layer=layer)
            except FacadeError as e:
                fail_from_facade(e, what="读取贡献失败")
            _print_detail(view)
            return

        views = _list_views(self._token, layer, kind, ns)
        if not views:
            console.print("[dim]（没有匹配的贡献）[/dim]")
            return
        if len(views) == 1:
            _print_detail(views[0])
            return
        emit_sections(
            "贡献详情",
            [(f"{v['kind']} {v['id']}", _detail_text(v))
             for v in views],
            toc_hint=lambda _name, i: (
                f"main.py contributions info {views[i - 1]['kind']} "
                f"{views[i - 1]['id']}"))


@ContributionsCommandNode.register("remove", permissions=CLI_PERMISSIONS,
                                   help="删除 dynamic 层的一条贡献")
class ContributionsRemoveCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("kind", metavar="KIND")
        parser.add_argument("ident", metavar="NS:NAME")

    def run(self, args: argparse.Namespace) -> None:
        kind = str(getattr(args, "kind", "") or "")
        if not kind:
            fail(Exit.USAGE, "remove 需要 KIND")
        ident = _parse_ident(str(getattr(args, "ident", "") or ""))
        try:
            _contribs(self._token).remove(kind, ident.namespace, ident.name)
        except FacadeError as e:
            fail_from_facade(e, what="删除动态贡献失败")
        console.print(f"[green]已删除动态贡献[/green]  {kind}  {ident}")


@ContributionsCommandNode.register("path", help="显示动态贡献文件路径")
class ContributionsPathCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("ns", nargs="?", default="", metavar="NS")

    def run(self, args: argparse.Namespace) -> None:
        session = self.session
        ns = str(getattr(args, "ns", "") or "")
        data_dir = session.get[PathsComponent]().data_dir
        if ns:
            try:
                path = overlay_path(data_dir, ns)
            except ValueError as e:
                fail(Exit.USAGE, f"命名空间非法：{e}")
            if path.is_file():
                console.print(str(path), soft_wrap=True)
            else:
                console.print(f"[dim]（不存在）{path}[/dim]", soft_wrap=True)
            return
        root = plugins_root(data_dir)
        files = sorted(root.glob(f"*/{FILENAME}"))
        if not files:
            console.print(f"[dim]（没有动态贡献文件）{root}[/dim]")
            return
        for path in files:
            console.print(str(path), soft_wrap=True)


__all__ = ["ContributionsCommandNode", "ContributionsInfoCommandNode",
           "ContributionsListCommandNode", "ContributionsPathCommandNode",
           "ContributionsRemoveCommandNode"]
