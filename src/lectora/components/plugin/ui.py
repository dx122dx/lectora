# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""前端整页应用的数据模型。

页面是插件预编译好的整页应用，宿主只负责按声明挂载与转发资产。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from lectora.components.config import ConfigError
from lectora.typecheck import FreeDict
from lectora.utils.paths import has_dotdot, norm_rel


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


def page_to_dict(spec: PageSpec) -> FreeDict:
    """页面规格的 JSON 友好视图（供宿主插件序列化）。"""
    return {
        "id": spec.id, "title": spec.title, "description": spec.description,
        "assets": spec.assets, "entry": spec.entry, "icon": spec.icon,
        "nav": spec.nav, "order": spec.order,
        "permissions": list(spec.permissions),
    }


__all__ = ["PageSpec", "page_from_item", "page_to_dict"]
