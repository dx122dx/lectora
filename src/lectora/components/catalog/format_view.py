# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""导出格式的能力视图：可设置选项与默认值（选项知识只来自模块 manifest）。

供 ``/api/formats`` 与任务类型表单共用；动态候选值仍按调用者 token 经 URI 解析。
"""
from __future__ import annotations

from typing import Any, Optional, TypedDict, cast

from lectora.utils.console import get_logger
from lectora.facade import Facade, FacadeError
from lectora.components.module.kinds import MODULE_KIND
from lectora.components.module.module import ModuleView, ParamProperty
from lectora.components.security import TokenLike
from lectora.typecheck import FreeDict, check_meta
from lectora.utils.identifier import BUILTIN_NAMESPACE, Identifier

_log = get_logger("catalog.format_view")


class FormatField(TypedDict, total=False):
    """格式的一个可设置选项（键来自模块 manifest ``user_params``）。"""

    key: str
    type: str
    enum: list[Any]
    examples: list[Any]
    default: Any
    description: str


class FormatView(TypedDict):
    """单个导出格式的能力视图。"""

    name: str
    description: str
    fields: list[FormatField]
    defaults: FreeDict


def _as_dict(value: Any) -> FreeDict:
    """外部 JSON 对象侧收窄：非对象 → 空对象。"""
    return cast(FreeDict, value) if isinstance(value, dict) else {}


def _as_dicts(value: Any) -> list[FreeDict]:
    """外部 JSON 数组里的对象项（非对象项丢弃）。"""
    if not isinstance(value, list):
        return []
    return [cast(FreeDict, x) for x in value if isinstance(x, dict)]


def _module_view(name: str, tok: Optional[TokenLike]) -> Optional[ModuleView]:
    """读一个模块的能力视图（``contributions.info``）。

    失败（无权限 / 未知模块）返回 ``None`` 并记 WARNING：调用方跳过该模块，
    不让整张格式表失败。
    """
    try:
        ident = Identifier.parse(name, default_namespace=BUILTIN_NAMESPACE)
    except ValueError:
        _log.warning("模块名非法 name=%r", name)
        return None
    try:
        view = Facade(tok).contributions.info(
            MODULE_KIND.id.qualified, ident.namespace, ident.name)
    except FacadeError as e:
        _log.warning("模块能力不可用 name=%r code=%s: %s",
                     name, e.code, e.message)
        return None
    payload = view["data"]
    return cast(ModuleView, payload) if isinstance(payload, dict) else None


def _examples_from(uri: str, tok: Optional[TokenLike]) -> list[str]:
    """按 schema 声明的来源 URI 取建议值（如 ``get://fonts/local`` 的族名）。

    ``examples_from`` 是 manifest 里的内部 URI，这里走 ``invoke`` 逃生门；
    取不到（无权限 / 未知资源）→ ``[]`` 并记 WARNING：建议值缺失不该让整张
    格式表失败（选项本身仍然可用）。
    """
    resp = Facade(tok).invoke(uri)
    if not resp.ok:
        info = _as_dict(resp.data)
        _log.warning("建议值来源不可用 uri=%r code=%s: %s", uri,
                     info.get("code"), info.get("message"))
        return []
    out: list[str] = []
    for item in _as_dicts(resp.data):
        name = item.get("family")
        if isinstance(name, str) and name and name not in out:
            out.append(name)
    return out


def _field_view(key: str, prop: ParamProperty, tok: Optional[TokenLike],
                sources: dict[str, list[str]]) -> FormatField:
    """``params_schema.properties.<key>`` → :class:`FormatField`（只带已知键）。"""
    field: FormatField = {"key": key}
    if "type" in prop:
        field["type"] = prop["type"]
    if "enum" in prop:
        field["enum"] = prop["enum"]
    if "examples" in prop:
        field["examples"] = prop["examples"]
    if "examples_from" in prop:
        uri = str(prop["examples_from"])
        if uri not in sources:
            sources[uri] = _examples_from(uri, tok)
        field["examples"] = sources[uri]      # 动态清单盖过静态声明
    if "default" in prop:
        field["default"] = prop["default"]
    if "description" in prop:
        field["description"] = prop["description"]
    return field


def _formats_view(formats: Any, tok: Optional[TokenLike]) -> list[FormatView]:
    """格式定义 + 能力视图（``/api/formats`` 与导出任务类型表单的共用视图）。"""
    cache: dict[str, Optional[ModuleView]] = {}
    sources: dict[str, list[str]] = {}
    out: list[FormatView] = []
    for fmt in _as_dicts(formats):
        fields: list[FormatField] = []
        seen: set[str] = set()
        defaults: FreeDict = {}
        for step in _as_dicts(fmt.get("pipeline")):
            name = step.get("module")
            if not isinstance(name, str) or not name:
                continue
            defaults.update(_as_dict(step.get("params")))
            if name not in cache:
                cache[name] = _module_view(name, tok)
            view = cache[name]
            if view is None:
                continue
            schema = view["params_schema"]
            props = schema["properties"] if schema is not None else {}
            for key in view["user_params"]:
                if key in seen:
                    continue
                seen.add(key)
                known = check_meta(_as_dict(props.get(key)), ParamProperty,
                                   where=f"formats/{name}")
                fields.append(_field_view(str(key), known, tok, sources))
        out.append(FormatView(
            name=str(fmt.get("id") or ""),
            description=str(fmt.get("description") or ""),
            fields=fields,
            defaults=defaults,
        ))
    return out


__all__ = ["FormatField", "FormatView", "_formats_view"]
