# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""整页应用契约：页面模型、解析、Kind 与资产读取。

页面类别归 webview 插件所有：``hooks.init`` 注册 ``lectora.webview:page`` 后，
声明 pages 的插件才能按 Kind 展开。宿主只负责按声明挂载与转发资产。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from lectora.components.config import ConfigError
from lectora.components.contribution import (
    Contribution, ContributionDecl, ContributionKind, ContributionSource,
    parse_file_declarations, read_json_list, source_plugin)
from lectora.typecheck import FreeDict
from lectora.utils.identifier import Identifier
from lectora.utils.paths import has_dotdot, norm_rel

if TYPE_CHECKING:
    from lectora.core.session import Session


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


def _parse_page(raw: Any, where: str) -> list[ContributionDecl]:
    return parse_file_declarations(raw, where)


def _pages_from_items(items: list[FreeDict], ns: str,
                      source: str) -> list[Contribution]:
    out: list[Contribution] = []
    for i, item in enumerate(items, start=1):
        where = f"pages#{i}"
        try:
            spec = page_from_item(item, where=where)
        except ConfigError as e:
            raise ConfigError(str(e)) from e
        out.append(Contribution(
            kind=PAGE_KIND.id, ident=Identifier(ns, spec.id), data=spec,
            name=spec.title, description=spec.description, source=source))
    return out


def _expand_page(decl: ContributionDecl, source: ContributionSource,
                 ns: str) -> list[Contribution]:
    items = read_json_list(source, decl.rel, what="页面",
                           list_fields=("permissions",))
    out: list[Contribution] = []
    for i, item in enumerate(items, start=1):
        where = f"pages.{decl.rel}#{i}"
        try:
            spec = page_from_item(item, where=where)
            ident = Identifier(ns, spec.id)
        except ConfigError:
            raise
        except ValueError as e:
            raise ConfigError(f"{where}：{e}") from e
        out.append(Contribution(
            kind=PAGE_KIND.id, ident=ident, data=spec,
            name=spec.title, description=spec.description,
            source=source_plugin(ns)))
    return out


PAGE_KIND = ContributionKind(
    id=Identifier("lectora.webview", "page"),
    singular="页面",
    provider="file",
    parse=_parse_page,
    expand=_expand_page,
    unique=True,
    from_items=_pages_from_items,
    to_view=page_to_dict,
)


def read_page_asset(session: "Session",
                    page: "Identifier | str", relpath: str = "") -> bytes:
    """读取受信插件页面声明资产目录内的文件。"""
    from lectora.components.contribution.component import \
        ContributionsComponent
    from lectora.components.plugin.component import PluginRegistryComponent

    contributions = session.get[ContributionsComponent]()
    contrib = contributions.resolve(PAGE_KIND.id, page)
    spec = contrib.data
    if not isinstance(spec, PageSpec):
        raise ValueError(f"页面 {contrib.qualified_name} 载荷类型非法")
    ns = contrib.ident.namespace
    reg = session.maybe[PluginRegistryComponent]()
    if reg is None or ns not in reg.manifests or reg.view is None:
        raise PermissionError(f"插件 {ns} 未激活")
    root = reg.roots.get(ns)
    if root is None:
        raise FileNotFoundError(f"插件 {ns} 内容不可用")
    info = next((i for i in reg.view.infos() if i.root is root), None)
    if info is None or not reg.view.is_trusted(info):
        raise PermissionError(f"插件 {ns} 未受信")
    sub = relpath if relpath else spec.entry
    if not isinstance(sub, str) or not sub:
        raise ValueError(f"资产路径非法：{relpath!r}")
    if sub.startswith(("/", "\\")) or has_dotdot(sub):
        raise ValueError(f"资产路径非法：{relpath!r}")
    return root.read_file_within(sub, root_rel=spec.assets)


def initialize() -> None:
    """插件 ``hooks.init``：把本插件的 Kind 注册进当前 Session。"""
    from lectora.components.contribution.component import \
        ContributionsComponent
    from lectora.core.session import Session

    session = Session.current()
    contributions = session.get[ContributionsComponent]()
    contributions.register_kind(PAGE_KIND)


__all__ = ["PageSpec", "page_from_item", "page_to_dict", "PAGE_KIND",
           "read_page_asset", "initialize"]
