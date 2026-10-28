# -*- coding: utf-8 -*-
"""插件沙箱的默认模块名单。

只放两类东西：

1. **纯计算标准库**——运算、文本、容器、序列化、哈希，跑完就结束，不碰
   文件系统 / 网络 / 进程；
2. **宿主 API 的安全子集**——插件写 ``Module`` / ``PluginScript`` 必需的
   基类与异常，逐个名字列，不用 ``__all__``（它会把 ``read_json`` /
   ``write_json_atomic`` 这类任意路径 I/O 一起带出来）。

需要网络的插件（``socket`` / ``urllib.request``）要在自己的
``plugin.json`` 里写 ``sandbox.allow``，由用户确认后加进来。
"""
from __future__ import annotations

import copy
from typing import Any


DEFAULT_MODULES: dict[str, Any] = {
    # -------- 数学与数值 -------- #
    "math": True,
    "cmath": True,
    "decimal": True,
    "fractions": True,
    "statistics": True,
    "random": True,
    # -------- 文本 -------- #
    "re": True,
    "string": True,
    "textwrap": True,
    "difflib": True,
    "unicodedata": True,
    "html": True,
    # argparse 的 FileType 会 open() 任意路径，逐名放行。
    "argparse": [
        "ArgumentParser", "Namespace", "ArgumentError", "ArgumentTypeError",
        "Action", "SUPPRESS", "REMAINDER", "PARSER", "ONE_OR_MORE",
        "ZERO_OR_MORE", "OPTIONAL",
    ],
    # -------- 容器与算法 -------- #
    "collections": True,
    "array": True,
    "heapq": True,
    "bisect": True,
    "queue": True,
    # -------- 函数式 -------- #
    "itertools": True,
    "functools": True,
    # operator 的 attrgetter / methodcaller 能按字符串取属性，绕过 _getattr_，
    # 所以逐名放行。
    "operator": [
        "add", "sub", "mul", "matmul", "truediv", "floordiv", "mod", "pow",
        "neg", "pos", "abs", "invert", "lshift", "rshift", "and_", "or_",
        "xor", "eq", "ne", "lt", "le", "gt", "ge", "not_", "truth", "is_",
        "is_not", "contains", "countOf", "indexOf", "itemgetter", "length_hint",
    ],
    # -------- 序列化 / 编码 -------- #
    "json": True,
    "base64": True,
    "binascii": True,
    "struct": True,
    # -------- 哈希 / 随机 -------- #
    "hashlib": True,
    "hmac": True,
    "secrets": True,
    "uuid": ["UUID", "uuid4", "uuid5", "NAMESPACE_DNS", "NAMESPACE_URL",
             "NAMESPACE_OID", "NAMESPACE_X500"],
    # -------- 类型与抽象 -------- #
    # typing 整模块会带进 get_type_hints（对字符串注解 eval），逐名给。
    "typing": [
        "Any", "Optional", "Union", "Callable", "Iterable", "Iterator",
        "Sequence", "Mapping", "MutableMapping", "MutableSequence", "Set",
        "FrozenSet", "Tuple", "List", "Dict", "Type", "Generic", "TypeVar",
        "Protocol", "TypedDict", "NamedTuple", "Literal", "Final", "ClassVar",
        "TYPE_CHECKING", "cast", "overload", "runtime_checkable", "NoReturn",
        "Never", "Self", "Annotated", "Generator", "AsyncGenerator",
        "AsyncIterable", "AsyncIterator", "Awaitable", "Coroutine",
        "ContextManager", "AsyncContextManager", "Pattern", "Match",
        "TypeAlias", "NotRequired", "Required", "Unpack", "TypeGuard",
        "ParamSpec", "Concatenate", "OrderedDict", "DefaultDict", "Counter",
        "Deque", "ChainMap", "AbstractSet", "ByteString", "Text",
        "get_args", "get_origin", "is_typeddict",
    ],
    "abc": True,
    "enum": True,
    "dataclasses": True,
    "contextlib": True,
    "pprint": True,
    "weakref": True,
    # -------- 有条件（只读、无网络） -------- #
    "datetime": True,
    "time": True,
    "calendar": True,
    "urllib": {"parse": True},
    # -------- 宿主 API 的安全子集 -------- #
    "src": {
        "plugin": {"script": "__safe__"},
        "module": {"module": "__safe__", "context": "__safe__"},
        "facade": "__safe__",
        "core": {
            "types": "__safe__",
            "retry": "__safe__",
            "console": "__safe__",
            "text": "__safe__",
        },
        "resource": {
            "asset": "__safe__",
            "links": "__safe__",
            "uri": "__safe__",
        },
        "typecheck": "__safe__",
    },
}


def default_modules() -> dict[str, Any]:
    """返回默认名单的深拷贝，避免配置字段的默认值被就地改写。"""
    return copy.deepcopy(DEFAULT_MODULES)


__all__ = ["DEFAULT_MODULES", "default_modules"]
