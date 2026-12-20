# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""pipeline 步骤入参守卫：形状 / kind / 载荷的声明、校验与静态收窄。

``Module.run`` 的入参是 ``Bundle | BundleGroup | None``：上一步可能给出单值、
一组分支或空（首步）。各模块手写同一段判断既重复又容易漏，八个装饰器把这层
搬到函数签名上：

===============================  =========  =============  ==============
装饰器                            收到 None  收到 Bundle    收到 BundleGroup
===============================  =========  =============  ==============
:func:`only_bundle`              报错       通过           报错
:func:`only_bundle_group`        报错       报错           通过（逐项校验）
:func:`only_bundle_or_group`     报错       通过           通过（逐项校验）
:func:`only_as_group`            报错       包成 1 元素组  原样
:func:`optional_bundle`          透传 None  通过           报错
:func:`optional_bundle_group`    透传 None  报错           通过（逐项校验）
:func:`optional_bundle_or_group` 透传 None  通过           通过（逐项校验）
:func:`optional_as_group`        透传 None  包成 1 元素组  原样
===============================  =========  =============  ==============

参数：

- ``kind``：比对 ``bundle.meta["kind"]``；组则逐项比对。
- ``data``：载荷形态，接受类、类元组、参数化泛型（``list[Chapter]``）或联合
  （``Path | str``）。参数化泛型只取 origin 做**一次** ``isinstance`` ——
  章节列表可达上千项，逐元素扫描没有收益；元素级正确性由业务自己判断。
- ``msg``：沿用模块原有报错文案；不给则按函数名派生标签自动生成。

``as_group`` 那两档是「统一收组」的语法糖：单值 Bundle 被包成只含这一项的
:class:`BundleGroup`，组原样放行，被装饰函数只需写 ``group.items``。包装不
复制内部 Bundle，对象同一性不变（临时目录回收按 item 判身份）。

校验失败抛 ``RuntimeError``，与各模块原有口径一致。包装器签名固定为
``(bundle, ctx)``，可直接赋给 :attr:`lectora.components.module.module.Module.run`；被装饰函数
自身用 ``Bundle[list[Chapter]]`` 这样的注解表达体内的收窄。
"""
from __future__ import annotations

from functools import wraps
from types import GenericAlias, UnionType
from typing import (TYPE_CHECKING, Any, Callable, TypeVar, Union, get_args,
                    get_origin, overload)

from lectora.components.module.bundle import Bundle, BundleGroup, KindedMeta
from lectora.typecheck import is_meta

__all__ = [
    "only_bundle", "only_bundle_group", "only_bundle_or_group", "only_as_group",
    "optional_bundle", "optional_bundle_group", "optional_bundle_or_group",
    "optional_as_group",
]

_R = TypeVar("_R")
#: 被装饰函数的载荷 / 注记 / 参数类型；只用于接收侧，不影响包装后的宽口径。
_DataT = TypeVar("_DataT")
_Meta = TypeVar("_Meta")
_ParamsT = TypeVar("_ParamsT")

if TYPE_CHECKING:
    from lectora.components.module.context import ModuleContext

    #: 包装后的入参与被装饰函数同形（载荷 / 注记 / 参数三个类型参数原样带出），
    #: ``_R`` 是原函数的返回类型；运行期校验由装饰器按模式做。
    _Wrapped = Callable[
        [Bundle[_DataT, _Meta] | BundleGroup[_DataT, _Meta] | None,
         ModuleContext[_ParamsT]], _R]

#: 位置参数可接受的载荷规格形态（与 :func:`_is_spec` 对应）。
_Spec = type | tuple[Any, ...] | GenericAlias | UnionType

#: 每种模式下允许的载体形态：(单值, 组)。
_MODES: dict[str, tuple[bool, bool]] = {
    "only_bundle": (True, False),
    "only_bundle_group": (False, True),
    "only_bundle_or_group": (True, True),
    "only_as_group": (True, True),
    "optional_bundle": (True, False),
    "optional_bundle_group": (False, True),
    "optional_bundle_or_group": (True, True),
    "optional_as_group": (True, True),
}

#: 收单值后要包装成单元素组的模式。
_AS_GROUP = frozenset({"only_as_group", "optional_as_group"})

#: 期望形态的兜底描述（未给 ``kind`` / ``data`` 时）。
_DEFAULT_NEED = {
    "only_bundle": "Bundle",
    "only_bundle_group": "BundleGroup",
    "only_bundle_or_group": "Bundle 或 BundleGroup",
    "only_as_group": "BundleGroup（单值会自动包装）",
    "optional_bundle": "Bundle",
    "optional_bundle_group": "BundleGroup",
    "optional_bundle_or_group": "Bundle 或 BundleGroup",
    "optional_as_group": "BundleGroup 或 None（单值会自动包装）",
}


# =========================================================================== #
# 规格解析
# =========================================================================== #

def _is_spec(value: Any) -> bool:
    """判断位置参数是「载荷规格」还是「被装饰函数」。"""
    return isinstance(value, (type, tuple)) or get_origin(value) is not None


def _classes(spec: Any) -> tuple[type, ...]:
    """把 ``data=`` 规格归一成 ``isinstance`` 可用的类元组。"""
    if isinstance(spec, tuple):
        return tuple(c for item in spec for c in _classes(item))
    origin = get_origin(spec)
    if origin in (Union, UnionType):
        return tuple(c for arg in get_args(spec) for c in _classes(arg))
    if origin is None:
        if isinstance(spec, type):
            return (spec,)
    elif isinstance(origin, type):
        return (origin,)
    raise TypeError(f"data= 只接受类 / 类元组 / 参数化泛型 / 联合，实际 {spec!r}")


def _type_name(spec: Any) -> str:
    """类型规格的可读名（用于报错文案）。"""
    if isinstance(spec, tuple):
        return " | ".join(_type_name(item) for item in spec)
    origin = get_origin(spec)
    if origin in (Union, UnionType):
        return " | ".join(_type_name(arg) for arg in get_args(spec))
    if origin is not None:
        args = ", ".join(_type_name(arg) for arg in get_args(spec))
        base = getattr(origin, "__name__", str(origin))
        return f"{base}[{args}]" if args else base
    return getattr(spec, "__name__", str(spec))


def _expected(mode: str, kind: str | None, spec: Any) -> str:
    """拼出「需要什么」：``chapters bundle（data 是 list[Chapter]）``。"""
    shape = _type_name(spec) if spec is not None else ""
    if kind:
        short = kind.rsplit(":", 1)[-1]
        return f"{short} bundle（data 是 {shape}）" if shape else f"{short} bundle"
    if shape:
        return f"data 为 {shape} 的 bundle"
    return _DEFAULT_NEED[mode]


def _label(fn: object) -> str:
    """函数名 → 步骤标签：``_run_fill_chapters`` → ``fill-chapters``。"""
    name = getattr(fn, "__name__", "") or "run"
    for prefix in ("_run_", "run_"):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    return name.replace("_", "-")


# =========================================================================== #
# 校验
# =========================================================================== #

def _kind_of(bundle: Bundle[Any, Any]) -> str:
    meta = bundle.meta
    if not is_meta(meta, KindedMeta):
        return ""
    return meta.get("kind") or ""


def _check_one(label: str, expected: str, kind: str | None,
               classes: tuple[type, ...], msg: str | None,
               bundle: Bundle[Any, Any], where: str = "") -> None:
    """校验单个 Bundle 的 kind 与载荷。"""
    prefix = f"{where}：" if where else ""
    if kind is not None:
        got = _kind_of(bundle)
        if got != kind:
            raise RuntimeError(
                msg or f"{label} 需要 {expected}，{prefix}实际 kind={got or '(无)'}")
    if classes and not isinstance(bundle.data, classes):
        raise RuntimeError(
            msg or f"{label} 需要 {expected}，"
                   f"{prefix}实际 data 是 {type(bundle.data).__name__}")


def _check_group(label: str, expected: str, kind: str | None,
                 classes: tuple[type, ...], msg: str | None,
                 group: BundleGroup[Any, Any]) -> None:
    """逐项校验组内 Bundle。"""
    for index, item in enumerate(group.items, 1):
        if not isinstance(item, Bundle):
            raise RuntimeError(
                msg or f"{label} 的 BundleGroup 第 {index} 项不是 Bundle"
                       f"（实际 {type(item).__name__}）")
        _check_one(label, expected, kind, classes, msg, item,
                   where=f"第 {index} 项")


def _admit(mode: str, label: str, expected: str, kind: str | None,
           classes: tuple[type, ...], msg: str | None,
           bundle: Bundle[Any, Any] | BundleGroup[Any, Any] | None
           ) -> Bundle[Any, Any] | BundleGroup[Any, Any] | None:
    """按模式放行或报错；``as_group`` 档把单值包装成单元素组。"""
    allow_single, allow_group = _MODES[mode]
    if bundle is None:
        if mode.startswith("optional_"):
            return None
        raise RuntimeError(msg or f"{label} 需要 {expected}，实际收到 None")
    if isinstance(bundle, BundleGroup):
        if not allow_group:
            raise RuntimeError(
                msg or f"{label} 需要 {expected}，实际收到 BundleGroup"
                       f"（{len(bundle.items)} 项）：请让上一步汇总后再进这一步")
        _check_group(label, expected, kind, classes, msg, bundle)
        return bundle
    if not isinstance(bundle, Bundle):
        raise RuntimeError(
            msg or f"{label} 需要 {expected}，实际收到 {type(bundle).__name__}")
    if not allow_single:
        raise RuntimeError(
            msg or f"{label} 需要 {expected}，实际收到单个 Bundle："
                   f"请让上一步按分支产出 BundleGroup")
    _check_one(label, expected, kind, classes, msg, bundle)
    if mode in _AS_GROUP:
        return BundleGroup(items=[bundle])
    return bundle


# =========================================================================== #
# 装饰器装配
# =========================================================================== #

def _decorate(mode: str, fn: Callable[..., Any], *, kind: str | None,
              spec: Any, msg: str | None) -> Any:
    label = _label(fn)
    classes = _classes(spec) if spec is not None else ()
    expected = _expected(mode, kind, spec)

    @wraps(fn)
    def wrapper(bundle: Bundle[Any, Any] | BundleGroup[Any, Any] | None,
                ctx: ModuleContext[Any]) -> Any:
        return fn(_admit(mode, label, expected, kind, classes, msg, bundle), ctx)

    return wrapper


def _guard(mode: str, first: Any = None, *, kind: str | None = None,
           data: Any = None, msg: str | None = None) -> Any:
    """八个装饰器的共同实现：区分「直接装饰」与「先传规格」。"""
    if first is not None and data is not None:
        raise TypeError("载荷规格只能给一处：位置参数或 data=")
    if first is not None and not _is_spec(first):
        return _decorate(mode, first, kind=kind, spec=None, msg=msg)
    spec = data if data is not None else first

    def decorate(fn: Callable[..., Any]) -> Any:
        return _decorate(mode, fn, kind=kind, spec=spec, msg=msg)

    return decorate


# =========================================================================== #
# 六个形状装饰器
# =========================================================================== #

@overload
def only_bundle(
    fn: Callable[[Bundle[_DataT, _Meta], ModuleContext[_ParamsT]], _R], /,
) -> _Wrapped[_DataT, _Meta, _ParamsT, _R]: ...
@overload
def only_bundle(
    spec: _Spec = ..., /, *, kind: str | None = ..., data: Any = ...,
    msg: str | None = ...,
) -> Callable[
    [Callable[[Bundle[_DataT, _Meta], ModuleContext[_ParamsT]], _R]],
    _Wrapped[_DataT, _Meta, _ParamsT, _R]]: ...
def only_bundle(first: Any = None, /, *, kind: str | None = None,
                data: Any = None, msg: str | None = None) -> Any:
    """必为单个 Bundle：组与 None 都报错。"""
    return _guard("only_bundle", first, kind=kind, data=data, msg=msg)


@overload
def only_bundle_group(
    fn: Callable[[BundleGroup[_DataT, _Meta], ModuleContext[_ParamsT]], _R], /,
) -> _Wrapped[_DataT, _Meta, _ParamsT, _R]: ...
@overload
def only_bundle_group(
    spec: _Spec = ..., /, *, kind: str | None = ..., data: Any = ...,
    msg: str | None = ...,
) -> Callable[
    [Callable[[BundleGroup[_DataT, _Meta], ModuleContext[_ParamsT]], _R]],
    _Wrapped[_DataT, _Meta, _ParamsT, _R]]: ...
def only_bundle_group(first: Any = None, /, *, kind: str | None = None,
                      data: Any = None, msg: str | None = None) -> Any:
    """必为 BundleGroup：单值与 None 都报错，组内逐项校验。"""
    return _guard("only_bundle_group", first, kind=kind, data=data, msg=msg)


@overload
def only_bundle_or_group(
    fn: Callable[
        [Bundle[_DataT, _Meta] | BundleGroup[_DataT, _Meta],
         ModuleContext[_ParamsT]], _R], /,
) -> _Wrapped[_DataT, _Meta, _ParamsT, _R]: ...
@overload
def only_bundle_or_group(
    spec: _Spec = ..., /, *, kind: str | None = ..., data: Any = ...,
    msg: str | None = ...,
) -> Callable[
    [Callable[
        [Bundle[_DataT, _Meta] | BundleGroup[_DataT, _Meta],
         ModuleContext[_ParamsT]], _R]],
    _Wrapped[_DataT, _Meta, _ParamsT, _R]]: ...
def only_bundle_or_group(first: Any = None, /, *, kind: str | None = None,
                         data: Any = None, msg: str | None = None) -> Any:
    """单值或组都收：None 报错，组内逐项校验。"""
    return _guard("only_bundle_or_group", first, kind=kind, data=data, msg=msg)


@overload
def optional_bundle(
    fn: Callable[[Bundle[_DataT, _Meta] | None, ModuleContext[_ParamsT]], _R],
    /) -> _Wrapped[_DataT, _Meta, _ParamsT, _R]: ...
@overload
def optional_bundle(
    spec: _Spec = ..., /, *, kind: str | None = ..., data: Any = ...,
    msg: str | None = ...,
) -> Callable[
    [Callable[[Bundle[_DataT, _Meta] | None, ModuleContext[_ParamsT]], _R]],
    _Wrapped[_DataT, _Meta, _ParamsT, _R]]: ...
def optional_bundle(first: Any = None, /, *, kind: str | None = None,
                    data: Any = None, msg: str | None = None) -> Any:
    """Bundle 或 None：None 原样透传，组报错。"""
    return _guard("optional_bundle", first, kind=kind, data=data, msg=msg)


@overload
def optional_bundle_group(
    fn: Callable[
        [BundleGroup[_DataT, _Meta] | None, ModuleContext[_ParamsT]], _R], /,
) -> _Wrapped[_DataT, _Meta, _ParamsT, _R]: ...
@overload
def optional_bundle_group(
    spec: _Spec = ..., /, *, kind: str | None = ..., data: Any = ...,
    msg: str | None = ...,
) -> Callable[
    [Callable[[BundleGroup[_DataT, _Meta] | None, ModuleContext[_ParamsT]], _R]],
    _Wrapped[_DataT, _Meta, _ParamsT, _R]]: ...
def optional_bundle_group(first: Any = None, /, *, kind: str | None = None,
                          data: Any = None, msg: str | None = None) -> Any:
    """BundleGroup 或 None：None 原样透传，单值报错，组内逐项校验。"""
    return _guard("optional_bundle_group", first, kind=kind, data=data, msg=msg)


@overload
def optional_bundle_or_group(
    fn: Callable[
        [Bundle[_DataT, _Meta] | BundleGroup[_DataT, _Meta] | None,
         ModuleContext[_ParamsT]], _R], /,
) -> _Wrapped[_DataT, _Meta, _ParamsT, _R]: ...
@overload
def optional_bundle_or_group(
    spec: _Spec = ..., /, *, kind: str | None = ..., data: Any = ...,
    msg: str | None = ...,
) -> Callable[
    [Callable[
        [Bundle[_DataT, _Meta] | BundleGroup[_DataT, _Meta] | None,
         ModuleContext[_ParamsT]], _R]],
    _Wrapped[_DataT, _Meta, _ParamsT, _R]]: ...
def optional_bundle_or_group(first: Any = None, /, *, kind: str | None = None,
                             data: Any = None, msg: str | None = None) -> Any:
    """单值、组或 None：None 原样透传，组内逐项校验。"""
    return _guard("optional_bundle_or_group", first, kind=kind, data=data,
                  msg=msg)


# =========================================================================== #
# 自动包组：单值 Bundle 包装成单元素 BundleGroup
# =========================================================================== #

@overload
def only_as_group(
    fn: Callable[[BundleGroup[_DataT, _Meta], ModuleContext[_ParamsT]], _R], /,
) -> _Wrapped[_DataT, _Meta, _ParamsT, _R]: ...
@overload
def only_as_group(
    spec: _Spec = ..., /, *, kind: str | None = ..., data: Any = ...,
    msg: str | None = ...,
) -> Callable[
    [Callable[[BundleGroup[_DataT, _Meta], ModuleContext[_ParamsT]], _R]],
    _Wrapped[_DataT, _Meta, _ParamsT, _R]]: ...
def only_as_group(first: Any = None, /, *, kind: str | None = None,
                  data: Any = None, msg: str | None = None) -> Any:
    """必为组：单值自动包成一元素组，组原样；None 报错。"""
    return _guard("only_as_group", first, kind=kind, data=data, msg=msg)


@overload
def optional_as_group(
    fn: Callable[[BundleGroup[_DataT, _Meta] | None, ModuleContext[_ParamsT]],
                 _R], /) -> _Wrapped[_DataT, _Meta, _ParamsT, _R]: ...
@overload
def optional_as_group(
    spec: _Spec = ..., /, *, kind: str | None = ..., data: Any = ...,
    msg: str | None = ...,
) -> Callable[
    [Callable[[BundleGroup[_DataT, _Meta] | None, ModuleContext[_ParamsT]], _R]],
    _Wrapped[_DataT, _Meta, _ParamsT, _R]]: ...
def optional_as_group(first: Any = None, /, *, kind: str | None = None,
                      data: Any = None, msg: str | None = None) -> Any:
    """组或 None：单值自动包成一元素组，None 原样透传。"""
    return _guard("optional_as_group", first, kind=kind, data=data, msg=msg)


__all__ = [
    "Bundle", "BundleGroup",
    "only_bundle", "only_bundle_group", "only_bundle_or_group", "only_as_group",
    "optional_bundle", "optional_bundle_group", "optional_bundle_or_group",
    "optional_as_group",
]
