# -*- coding: utf-8 -*-
"""运行期守卫：受限内建 + 属性逃逸黑名单。

编译期已经放开了 ``_`` 前缀（插件要用 ``self._cache``、``__init__``），所以
真正的边界落在这里：

- :data:`ESCAPE_ATTRS` 是**禁止触碰**的属性名集合。拦的是「从对象掏回类型 /
  函数 / 帧 / 全局命名空间」这条路，典型链条
  ``obj.__class__.__mro__[1].__subclasses__()`` → ``__init__.__globals__`` →
  ``__builtins__``，任何一环被挡，链条就断。
- 内建 ``getattr`` / ``setattr`` / ``delattr`` 同步包装，否则
  ``getattr(obj, "__class__")`` 直接绕过 ``_getattr_``。
- 写操作不再用 ``full_write_guard``（它只认 ``__guarded_setattr__`` 协议，
  普通对象赋值会 TypeError），换成允许普通属性赋值、只拦逃逸名的代理。
"""
from __future__ import annotations

import operator
import string as _string
import sys
from typing import Any, Callable

from RestrictedPython.Eval import (default_guarded_getitem,
                                   default_guarded_getiter)
from RestrictedPython.Guards import (guarded_iter_unpack_sequence,
                                     guarded_unpack_sequence, safe_builtins,
                                     safe_globals, safer_getattr)
from RestrictedPython.PrintCollector import PrintCollector

#: 一旦能取到，就能顺着类型 / 函数 / 帧摸回真实命名空间。
ESCAPE_ATTRS = frozenset({
    # 类型链条
    "__class__", "__bases__", "__base__", "__mro__", "__subclasses__",
    "__subclasshook__", "__init_subclass__", "__objclass__",
    # 函数 / 代码 / 闭包
    "__globals__", "__builtins__", "__code__", "__closure__",
    "__defaults__", "__kwdefaults__", "__annotations__", "__func__",
    "__self__", "__wrapped__", "__dict__",
    # 属性协议与序列化
    "__getattribute__", "__getattr__", "__setattr__", "__delattr__",
    "__reduce__", "__reduce_ex__", "__getstate__", "__setstate__",
    # 模块装载器
    "__loader__", "__spec__", "__import__", "__build_class__",
    # 宿主对象的私有字段（PluginContext._ctx 后面挂着 vfs / http / out_dir）
    "_ctx", "_token", "_access_token", "_security", "_session", "_config",
    "_app", "_facade", "_vfs", "_http", "_lock_dir", "_out_dir",
    "_registry", "_uri_cache", "_constants_cache",
    # 帧 / 生成器 / 协程 / traceback
    "f_back", "f_code", "f_globals", "f_locals", "f_builtins", "f_trace",
    "gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code",
    "cr_await", "ag_frame", "ag_code", "ag_await", "tb_frame", "tb_next",
})

#: 允许作为「元信息」读取的 dunder（字符串 / 布尔，拿不到对象图）。
_SAFE_DUNDER = frozenset({
    "__name__", "__doc__", "__file__", "__package__", "__all__", "__safe__",
    "__version__", "__qualname__", "__module__",
})

_MISSING = object()


class SandboxAttributeError(AttributeError):
    """沙箱拒绝的属性访问。"""


def _deny(name: str) -> SandboxAttributeError:
    return SandboxAttributeError(
        f"沙箱不允许访问 {name!r}：它能把真实命名空间带回受限代码")


#: ``string.Formatter`` / ``str.format`` 能按字段名（含 ``__globals__``）取对象，
#: 是绕过 ``_getattr_`` 的第二条读属性通道。
_FORMATTER_UNSAFE = frozenset(("format", "format_map", "get_field",
                               "get_value", "vformat"))


def _is_formatter(obj: Any) -> bool:
    return (isinstance(obj, _string.Formatter)
            or (isinstance(obj, type) and issubclass(obj, _string.Formatter)))


def safe_getattr(obj: Any, name: Any, *default: Any) -> Any:
    """``_getattr_`` / 内建 ``getattr`` 的实现。"""
    if not isinstance(name, str):
        raise TypeError("属性名必须是 str")
    if name in ESCAPE_ATTRS:
        raise _deny(name)
    if (name.startswith("__") and name.endswith("__")
            and name not in _SAFE_DUNDER):
        # 未列名的 dunder 一律不给：新 dunder 可能自带逃逸面。
        raise _deny(name)
    if name in _FORMATTER_UNSAFE:
        if _is_formatter(obj):
            raise _deny(f"string.Formatter.{name}")
        if (name in ("format", "format_map") and isinstance(obj, str)):
            raise _deny(f"str.{name}")
    if default:
        return getattr(obj, name, default[0])
    return getattr(obj, name)


def safe_hasattr(obj: Any, name: Any) -> bool:
    try:
        safe_getattr(obj, name)
    except (AttributeError, TypeError):
        return False
    return True


def safe_setattr(obj: Any, name: Any, value: Any) -> None:
    if not isinstance(name, str) or name in ESCAPE_ATTRS:
        raise _deny(str(name))
    setattr(obj, name, value)


def safe_delattr(obj: Any, name: Any) -> None:
    if not isinstance(name, str) or name in ESCAPE_ATTRS:
        raise _deny(str(name))
    delattr(obj, name)


class _WriteProxy:
    """``_write_`` 的返回值：普通属性/下标可写，逃逸名拒绝。"""

    __slots__ = ("_target",)

    def __init__(self, target: Any) -> None:
        object.__setattr__(self, "_target", target)

    def __getattr__(self, name: str) -> Any:
        # ``self.x += 1`` 会先读一次 _write_(self).x，读也要过黑名单。
        return safe_getattr(object.__getattribute__(self, "_target"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        safe_setattr(object.__getattribute__(self, "_target"), name, value)

    def __delattr__(self, name: str) -> None:
        safe_delattr(object.__getattribute__(self, "_target"), name)

    def __setitem__(self, key: Any, value: Any) -> None:
        object.__getattribute__(self, "_target")[key] = value

    def __delitem__(self, key: Any) -> None:
        del object.__getattribute__(self, "_target")[key]


def safe_write(obj: Any) -> Any:
    """写入守卫：dict / list 原样返回，其余包一层 :class:`_WriteProxy`。"""
    if type(obj) in (dict, list):
        return obj
    return _WriteProxy(obj)


class LivePrinter:
    """插件的 ``print``：直接写 stdout，不像调试控制台那样收集回显。"""

    def __init__(self) -> None:
        self._printed = False

    def __call__(self, _getattr_: Any = None) -> "LivePrinter":
        # RestrictedPython 会把 _print_ 当工厂调一次（传入 _getattr_）。
        return self

    def write(self, text: str) -> None:
        sys.stdout.write(text)

    def _call_print(self, *objects: Any, **kwargs: Any) -> None:
        print(*objects, **kwargs)


def _apply(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    return func(*args, **kwargs)


_INPLACE: dict[str, Callable[[Any, Any], Any]] = {
    "+=": operator.iadd, "-=": operator.isub, "*=": operator.imul,
    "/=": operator.itruediv, "//=": operator.ifloordiv,
    "%=": operator.imod, "**=": operator.ipow, "@=": operator.imatmul,
    "&=": operator.iand, "|=": operator.ior, "^=": operator.ixor,
    ">>=": operator.irshift, "<<=": operator.ilshift,
}


def _inplacevar(op: str, left: Any, right: Any) -> Any:
    try:
        return _INPLACE[op](left, right)
    except KeyError:
        raise ValueError(f"不支持的增量运算：{op}") from None


#: 在 safe_builtins 之上补的常用内建；每一项都自己先过一遍逃逸面。
_EXTRA_BUILTINS: dict[str, Any] = {
    "getattr": safe_getattr,
    "hasattr": safe_hasattr,
    "setattr": safe_setattr,
    "delattr": safe_delattr,
    "object": object,
    "type": type,
    "super": super,
    "property": property,
    "staticmethod": staticmethod,
    "classmethod": classmethod,
    "dict": dict,
    "list": list,
    "set": set,
    "frozenset": frozenset,
    "bytearray": bytearray,
    "memoryview": memoryview,
    "enumerate": enumerate,
    "map": map,
    "filter": filter,
    "iter": iter,
    "next": next,
    "reversed": reversed,
    "min": min,
    "max": max,
    "sum": sum,
    "any": any,
    "all": all,
    "format": format,
    "dir": dir,
}


def build_namespace(importer: Callable[..., Any] | None, *,
                    strict_attr: bool = True,
                    printer: Any = None,
                    plugin_builtins: bool = True,
                    write_guard: Callable[[Any], Any] | None = None
                    ) -> dict[str, Any]:
    """构造受限执行命名空间。

    ``importer`` 是受控 ``__import__``；``strict_attr=False`` 时沿用
    RestrictedPython 的 ``safer_getattr``（调试控制台要它把缺失属性交给
    代理自己报错），插件侧用严格版。

    ``plugin_builtins=False`` 保持 ``safe_builtins`` 原样，供调试控制台维持
    既有行为；插件侧才补 ``object`` / ``super`` / ``getattr`` 这些。
    """
    namespace: dict[str, Any] = dict(safe_globals)
    builtins_ns: dict[str, Any] = dict(safe_builtins)
    builtins_ns.pop("_getattr_", None)
    if plugin_builtins:
        builtins_ns.update(_EXTRA_BUILTINS)
    builtins_ns["__import__"] = importer
    namespace["__builtins__"] = builtins_ns
    if printer is None:
        printer = LivePrinter() if plugin_builtins else PrintCollector
    namespace.update({
        "_getattr_": safe_getattr if strict_attr else safer_getattr,
        "_write_": write_guard or safe_write,
        "_getitem_": default_guarded_getitem,
        "_getiter_": default_guarded_getiter,
        "_iter_unpack_sequence_": guarded_iter_unpack_sequence,
        "_unpack_sequence_": guarded_unpack_sequence,
        "_apply_": _apply,
        "_inplacevar_": _inplacevar,
        "_print_": printer,
        "__metaclass__": type,
    })
    return namespace


__all__ = [
    "ESCAPE_ATTRS", "LivePrinter", "SandboxAttributeError", "build_namespace",
    "safe_delattr", "safe_getattr", "safe_hasattr", "safe_setattr",
    "safe_write",
]
