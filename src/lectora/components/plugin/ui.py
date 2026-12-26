# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""前端页面与声明式面板的数据模型。

页面是插件预编译好的整页应用，宿主只负责按声明挂载与转发资产；面板是纯数据，
由 webview 宿主按固定组件集渲染，不执行插件脚本。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from lectora.components.config import ConfigError
from lectora.typecheck import FreeDict
from lectora.utils.paths import has_dotdot, norm_rel

PANEL_SLOT_RE = re.compile(r"^[a-z][a-z0-9._-]*$")


@dataclass(frozen=True)
class PageSpec:
    """一个整页应用贡献。``entry`` 相对 ``assets`` 目录。"""

    id: str
    title: str
    assets: str
    entry: str = "index.html"
    description: str = ""
    icon: str = ""
    nav: bool = True
    order: int = 100
    permissions: tuple[str, ...] = ()


@dataclass(frozen=True)
class PanelSpec:
    """一个声明式面板贡献。"""

    id: str
    title: str
    slot: str
    blocks: tuple[FreeDict, ...] = field(default_factory=tuple)
    description: str = ""
    order: int = 100
    source: str = ""
    permissions: tuple[str, ...] = ()


def _rel_path(value: Any, *, what: str) -> str:
    raw = str(value or "").strip()
    if not raw or raw.startswith(("/", "\\")) or has_dotdot(raw):
        raise ConfigError(f"{what} 必须是插件内相对路径：{raw!r}")
    rel = norm_rel(raw)
    if not rel:
        raise ConfigError(f"{what} 不能为空路径：{raw!r}")
    return rel


def _permissions(value: Any, *, where: str, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError(f"{where} 的 {field_name} 必须是数组")
    out: list[str] = []
    for i, item in enumerate(value, start=1):
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(
                f"{where} 的 {field_name} 第 {i} 项必须是非空字符串")
        text = item.strip()
        if text.startswith("!"):
            raise ConfigError(
                f"{where} 的 {field_name} 第 {i} 项不能是否定权限：{text!r}")
        out.append(text)
    return tuple(out)


def page_from_item(item: FreeDict, *, where: str) -> PageSpec:
    pid = str(item.get("id") or "").strip()
    if not pid:
        raise ConfigError(f"{where} 缺少 id")
    assets = _rel_path(item.get("assets"), what=f"{where} 的 assets")
    entry = _rel_path(item.get("entry") or "index.html",
                      what=f"{where} 的 entry")
    desc = str(item.get("description") or "")
    icon = str(item.get("icon") or "").strip()
    nav_raw = item.get("nav", True)
    nav = nav_raw if isinstance(nav_raw, bool) else str(nav_raw).lower() in (
        "1", "true", "yes", "on")
    try:
        order = int(item.get("order", 100))
    except (TypeError, ValueError) as e:
        raise ConfigError(f"{where} 的 order 必须是整数") from e
    return PageSpec(
        id=pid,
        title=str(item.get("title") or item.get("name") or "").strip(),
        assets=assets,
        entry=entry,
        description=desc,
        icon=icon,
        nav=nav,
        order=order,
        permissions=_permissions(item.get("permissions"), where=where,
                                 field_name="permissions"),
    )


def _panel_block(block: Any, *, where: str) -> FreeDict:
    if not isinstance(block, dict):
        raise ConfigError(f"{where} 的 blocks 每项必须是对象")
    kind = str(block.get("type") or "").strip()
    if kind == "text":
        text = str(block.get("text") or "")
        return {"type": "text", "text": text}
    if kind == "fields":
        raw_fields = block.get("fields")
        if not isinstance(raw_fields, list):
            raise ConfigError(f"{where} 的 fields 块需要数组 fields")
        fields: list[FreeDict] = []
        for i, raw in enumerate(raw_fields, start=1):
            if not isinstance(raw, dict):
                raise ConfigError(f"{where} 的 fields 第 {i} 项必须是对象")
            label = str(raw.get("label") or "").strip()
            value = str(raw.get("value") or "")
            if not label:
                raise ConfigError(f"{where} 的 fields 第 {i} 项缺少 label")
            fields.append({"label": label, "value": value})
        return {"type": "fields", "fields": fields}
    if kind == "actions":
        raw_actions = block.get("actions")
        if not isinstance(raw_actions, list):
            raise ConfigError(f"{where} 的 actions 块需要数组 actions")
        actions: list[FreeDict] = []
        for i, raw in enumerate(raw_actions, start=1):
            if not isinstance(raw, dict):
                raise ConfigError(f"{where} 的 actions 第 {i} 项必须是对象")
            label = str(raw.get("label") or "").strip()
            uri = str(raw.get("uri") or "").strip()
            if not label or not uri:
                raise ConfigError(
                    f"{where} 的 actions 第 {i} 项需要 label 与 uri")
            action: FreeDict = {"label": label, "uri": uri}
            confirm = str(raw.get("confirm") or "").strip()
            if confirm:
                action["confirm"] = confirm
            actions.append(action)
        return {"type": "actions", "actions": actions}
    raise ConfigError(f"{where} 含未知面板块类型：{kind!r}")


def panel_from_item(item: FreeDict, *, where: str) -> PanelSpec:
    pid = str(item.get("id") or "").strip()
    if not pid:
        raise ConfigError(f"{where} 缺少 id")
    title = str(item.get("title") or item.get("name") or "").strip()
    slot = str(item.get("slot") or "").strip()
    if not PANEL_SLOT_RE.fullmatch(slot):
        raise ConfigError(f"{where} 的 slot 非法：{slot!r}")
    raw_blocks = item.get("blocks", [])
    if not isinstance(raw_blocks, list):
        raise ConfigError(f"{where} 的 blocks 必须是数组")
    blocks = tuple(_panel_block(block, where=where) for block in raw_blocks)
    try:
        order = int(item.get("order", 100))
    except (TypeError, ValueError) as e:
        raise ConfigError(f"{where} 的 order 必须是整数") from e
    source = str(item.get("source") or "").strip()
    return PanelSpec(
        id=pid,
        title=title,
        slot=slot,
        blocks=blocks,
        description=str(item.get("description") or ""),
        order=order,
        source=source,
        permissions=_permissions(item.get("permissions"), where=where,
                                 field_name="permissions"),
    )


def page_to_dict(spec: PageSpec) -> FreeDict:
    """页面规格的 JSON 友好视图（供宿主插件序列化）。"""
    return {
        "id": spec.id, "title": spec.title, "description": spec.description,
        "assets": spec.assets, "entry": spec.entry, "icon": spec.icon,
        "nav": spec.nav, "order": spec.order,
        "permissions": list(spec.permissions),
    }


def panel_to_dict(spec: PanelSpec) -> FreeDict:
    """面板规格的 JSON 友好视图（供宿主插件序列化）。"""
    return {
        "id": spec.id, "title": spec.title, "description": spec.description,
        "slot": spec.slot, "order": spec.order, "source": spec.source,
        "permissions": list(spec.permissions),
        "blocks": [dict(block) for block in spec.blocks],
    }


__all__ = [
    "PageSpec", "PanelSpec", "page_from_item", "panel_from_item",
    "page_to_dict", "panel_to_dict",
]
