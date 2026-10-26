# -*- coding: utf-8 -*-
"""contributions：只读登记项 + 删除动态层条目。

写入口只有「用户直接改 ``data/plugins/<ns>/contributions.json``」；
``remove`` 也只走 ``get://contribution/dynamic/remove/...``，不在这里重写
overlay 逻辑。动态层读/删不需要加载插件代码。
"""
from __future__ import annotations

import json
import urllib.parse

from ...core.console import console, get_logger
from ...core.identifier import Identifier
from ...core.session import Session
from ...plugin.overlay import FILENAME, overlay_path
from .._errors import fail, fail_from_response
from .._exit import Exit
from .._render import emit, emit_sections, table

_log = get_logger("cli.contributions")


def _q(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def _resolve(session: Session, path: str, *, what: str):
    resp = session.uri_registry.resolve(
        f"get://contribution/{path}", token=session.cli_token)
    if not resp.ok:
        fail_from_response(resp, what=what)
    return resp.data


def _parse_ident(text: str) -> Identifier:
    try:
        ident = Identifier.parse(text)
    except ValueError as e:
        fail(Exit.USAGE, f"标识符非法：{text}（{e}）")
    if ident.is_bare:
        fail(Exit.USAGE, f"需要限定名 ns:name：{text}")
    return ident


def _detail_text(view: dict) -> str:
    data = view.get("data")
    data_s = json.dumps(data, ensure_ascii=False, indent=2) \
        if isinstance(data, (dict, list)) else str(data)
    lines = [
        f"类别    : {view.get('kind', '')}",
        f"标识    : {view.get('id', '')}",
        f"命名空间: {view.get('ns', '')}",
        f"名称    : {view.get('name') or '（未命名）'}",
        f"描述    : {view.get('desc') or ''}",
        f"来源    : {view.get('source', '')}",
        "数据    :",
        data_s,
    ]
    return "\n".join(lines)


def _list_views(session: Session, layer: str, kind: str, ns: str) -> list[dict]:
    path = f"{layer}/list"
    if kind:
        path += f"/{_q(kind)}"
        if ns:
            path += f"/{_q(ns)}"
    views = _resolve(session, path, what="读取贡献失败")
    if ns and not kind:
        views = [v for v in views if v.get("ns") == ns]
    return list(views or [])


def cmd_contributions(session: Session) -> None:
    args = session.args
    action = str(getattr(args, "contributions_cmd", "") or "")
    layer = str(getattr(args, "layer", "all") or "all")
    kind = str(getattr(args, "kind", "") or "")
    ns = str(getattr(args, "ns", "") or "")
    log = get_logger("cli.contributions")
    log.debug("contributions action=%s layer=%s kind=%s ns=%s",
              action, layer, kind, ns)

    if action == "path":
        _cmd_path(session, ns)
        return

    if action == "remove":
        ident_text = str(getattr(args, "ident", "") or "")
        if not kind:
            fail(Exit.USAGE, "remove 需要 KIND")
        ident = _parse_ident(ident_text)
        resp = session.uri_registry.resolve(
            "get://contribution/dynamic/remove/"
            f"{_q(kind)}/{_q(ident.namespace)}/{_q(ident.name)}",
            token=session.cli_token)
        if not resp.ok:
            fail_from_response(resp, what="删除动态贡献失败")
        console.print(f"[green]已删除动态贡献[/green]  {kind}  {ident}")
        return

    if action == "list":
        views = _list_views(session, layer, kind, ns)
        if not views:
            console.print("[dim]（没有匹配的贡献）[/dim]")
            return
        rows = [{
            "kind": v.get("kind", ""),
            "id": v.get("id", ""),
            "name": v.get("name") or "",
            "source": v.get("source", ""),
            "desc": v.get("desc") or "",
        } for v in views]
        emit(table(rows, [("kind", "类别"), ("id", "标识"),
                          ("name", "名称"), ("source", "来源"),
                          ("desc", "描述")]))
        return

    if action == "info":
        ident_text = str(getattr(args, "ident", "") or "")
        if ident_text:
            if not kind:
                fail(Exit.USAGE, "info 指定标识时需要 KIND")
            ident = _parse_ident(ident_text)
            view = _resolve(
                session,
                f"{layer}/info/{_q(kind)}/{_q(ident.namespace)}/{_q(ident.name)}",
                what="读取贡献失败")
            console.print(f"[cyan]▸ {view.get('name') or view.get('id')}[/cyan]")
            console.print(_detail_text(view))
            return

        views = _list_views(session, layer, kind, ns)
        if not views:
            console.print("[dim]（没有匹配的贡献）[/dim]")
            return
        if len(views) == 1:
            view = views[0]
            console.print(f"[cyan]▸ {view.get('name') or view.get('id')}[/cyan]")
            console.print(_detail_text(view))
            return
        emit_sections(
            "贡献详情",
            [(f"{v.get('kind')} {v.get('id')}", _detail_text(v))
             for v in views],
            toc_hint=lambda _name, i: (
                f"main.py contributions info {views[i - 1].get('kind')} "
                f"{views[i - 1].get('id')}"))
        return

    fail(Exit.USAGE, f"未知 contributions 动作：{action}")


def _cmd_path(session: Session, ns: str) -> None:
    data_dir = session.data_dir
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
    root = data_dir / "plugins"
    files = sorted(root.glob(f"*/{FILENAME}"))
    if not files:
        console.print(f"[dim]（没有动态贡献文件）{root}[/dim]")
        return
    for path in files:
        console.print(str(path), soft_wrap=True)


__all__ = ["cmd_contributions"]
