# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""模块参数的 TypedDict 声明与 JSON Schema 编译。

模块不再手写 ``{"properties": {...}}``：声明一个 TypedDict，字段用
``Annotated[..., Param(...)]`` 附着 UI 元数据，manifest 构建时由
:func:`schema_from_typeddict` 编译成现有的 JSON 形状（``ModuleView`` /
``$params_schema.properties.*`` / UI 选项表都按这个形状读）。

TypedDict 的 ``Annotated`` 里只放 :class:`Param`；其余元数据（必填）由
``Required`` / ``NotRequired`` / ``total`` 决定。
"""
from __future__ import annotations

import builtins
import sys
import typing
from dataclasses import dataclass
from types import UnionType
from typing import (Annotated, Any, Literal, NotRequired, Required, TypedDict,
                    Union, get_args, get_origin, is_typeddict)

from lectora.utils._typing import TypedDictType
from lectora.utils.sentinels import MISSING


class ParamProperty(TypedDict, total=False):
    """``params_schema.properties.<key>`` 的已知键（JSON Schema 词表）。

    - ``enum``：**闭合**取值集 —— 模块只认这几个值（UI 渲染成固定下拉）；
    - ``examples``：**建议**值 —— 可选可自定义（不代表模块的能力上限，
      例如 txt-render 的 encoding 能写任何 Python 编解码名）；
    - ``examples_from``：建议值的**来源内部 URI**（动态清单，如本机字体
      ``get://fonts/local``）—— 本机相关的清单不适合写死在 manifest 里；
    - ``default``：缺省值（UI 初始值 / 未传时模块内部的兜底）。
    """

    type: str                       # "string" | "integer" | "number" |
                                    # "boolean" | "array" | "object"
    description: str
    enum: list[Any]                 # 闭合取值集
    examples: list[Any]             # 建议值（开放，不构成限制）
    examples_from: str              # 建议值来源（内部 URI）
    default: Any                    # 缺省值


class ParamsSchema(TypedDict):
    """``params_schema`` 的已知键契约（编译产物，模块不直接写）。"""

    properties: dict[str, ParamProperty]
    #: 仅当有必填参数时输出
    required: NotRequired[list[str]]


@dataclass(frozen=True)
class Param:
    """单个参数的 UI 元数据（挂在字段的 ``Annotated`` 上）。

    ``default`` 用 :data:`~lectora.utils.sentinels.MISSING` 区分「没声明」与显式
    ``None``：没声明就不输出 ``default`` 键，UI 不预填。
    """

    default: Any = MISSING
    description: str = ""
    enum: tuple[Any, ...] | None = None
    examples: tuple[Any, ...] | None = None
    examples_from: str = ""


_JSON_TYPES: dict[type, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
    tuple: "array",
}

_NONE_TYPE = type(None)


def _unwrap(hint: Any) -> tuple[Any, Param | None, bool | None]:
    """剥掉 ``Annotated`` / ``Required`` / ``NotRequired`` 包装。

    返回 ``(基础类型, Param 元数据, 是否必填)``；两者都可能嵌套，故循环。
    """
    param: Param | None = None
    marked: bool | None = None
    while True:
        origin = get_origin(hint)
        if origin is Required:
            marked = True
            hint = get_args(hint)[0]
            continue
        if origin is NotRequired:
            marked = False
            hint = get_args(hint)[0]
            continue
        if origin is Annotated:
            args = get_args(hint)
            hint = args[0]
            for meta in args[1:]:
                if isinstance(meta, Param):
                    param = meta
            continue
        return hint, param, marked


def _strip_optional(hint: Any) -> Any:
    """``Optional[T]`` / ``T | None`` → ``T``（其它原样）。"""
    origin = get_origin(hint)
    if origin not in (Union, UnionType):
        return hint
    args = [a for a in get_args(hint) if a is not _NONE_TYPE]
    return args[0] if len(args) == 1 else hint


def _json_type(hint: Any) -> str | None:
    """Python 类型 → JSON Schema ``type``；无法映射返回 ``None``。"""
    origin = get_origin(hint)
    if origin is None:
        return _JSON_TYPES.get(hint)
    if origin in (list, tuple):
        return "array"
    if origin is dict:
        return "object"
    return None


def _property(hint: Any, param: Param | None) -> ParamProperty:
    """单个字段 → ``ParamProperty``（只写有值的键）。"""
    base = _strip_optional(hint)

    prop: ParamProperty = {}
    type_name = _json_type(base)
    if type_name:
        prop["type"] = type_name

    literal = get_origin(base) is Literal
    if literal:
        values = list(get_args(base))
        prop["enum"] = values
        if not type_name and values:
            scalar = _json_type(type(values[0]))
            if scalar:
                prop["type"] = scalar

    if param is None:
        return prop
    if param.description:
        prop["description"] = param.description
    if param.enum is not None and not literal:
        prop["enum"] = list(param.enum)
    if param.examples is not None:
        prop["examples"] = list(param.examples)
    if param.examples_from:
        prop["examples_from"] = param.examples_from
    if param.default is not MISSING:
        prop["default"] = param.default
    return prop


def _globalns(td: Any) -> dict[str, object]:
    """注解求值用的全局命名空间。

    插件模块由宿主以 ``spec.loader.exec_module`` 等方式加载，可能不在
    ``sys.modules`` 里；此时用 ``typing`` / ``builtins`` / :class:`Param`
    兜底（参数注解只允许基础类型与 Param）。模块正常注册时用其真实
    globals，模块自定义类型仍可解析。
    """
    module = sys.modules.get(str(getattr(td, "__module__", "")))
    if module is not None:
        return vars(module)
    ns: dict[str, object] = dict(vars(typing))
    ns.update(vars(builtins))
    ns["Param"] = Param
    return ns


def _hints(td: Any) -> dict[str, object]:
    """逐字段求值 ``__annotations__``（含基类）。

    不用 ``typing.get_type_hints``：它在 Python 3.15 会优先按模块名去
    ``sys.modules`` 取 globals（``prefer_fwd_module``），插件模块不在表里时
    解析失败。这里的命名空间由 :func:`_globalns` 决定，行为可控。
    """
    ns = _globalns(td)
    raw: dict[str, object] = {}
    for base in reversed(getattr(td, "__mro__", (td,))):
        raw.update(getattr(base, "__annotations__", {}) or {})
    out: dict[str, object] = {}
    for key, hint in raw.items():
        arg = getattr(hint, "__forward_arg__", None)
        # 注解来源是已过 hash 信任的插件，ns 又含 builtins：这里的求值等价
        # 于执行插件自己写的表达式。若将来放行未信任插件，必须先改成白名单
        # 求值（或 ast 白名单遍历）再放宽，否则这里就是任意代码执行路径。
        if isinstance(hint, str):
            hint = eval(hint, ns)
        elif arg is not None:
            hint = eval(arg, ns)
        out[key] = hint
    return out


def schema_from_typeddict(td: TypedDictType) -> ParamsSchema:
    """TypedDict → ``params_schema``（现有 JSON 形状）。

    - 字段类型 → ``properties.<key>.type``；``Optional[T]`` 取 ``T``；
      ``Literal[...]`` 的值直接作 ``enum``（没写 ``Param(enum=...)`` 时）。
    - 必填由 ``Required`` / ``NotRequired`` / ``total`` 决定，写进 ``required``。
    - 没写 ``Param(default=...)`` 不输出 ``default`` 键。
    """
    if not is_typeddict(td):
        raise TypeError(f"params 需要 TypedDict 类，实际 {td!r}")

    hints = _hints(td)
    required_keys = set(getattr(td, "__required_keys__", ()) or ())

    properties: dict[str, ParamProperty] = {}
    required: list[str] = []
    for key, hint in hints.items():
        base, param, marked = _unwrap(hint)
        properties[key] = _property(base, param)
        is_required = marked if marked is not None else key in required_keys
        if is_required:
            required.append(key)

    schema: ParamsSchema = {"properties": properties}
    if required:
        schema["required"] = required
    return schema


__all__ = [
    "Param", "ParamProperty", "ParamsSchema", "TypedDictType",
    "schema_from_typeddict",
]
