# -*- coding: utf-8 -*-
"""沙箱可达性标记。

模块用 **模块级 ``__safe__`` 名单**声明哪些名字可以交给沙箱代码，而不是
把 ``__all__`` 一股脑放行——``__all__`` 是「模块作者眼里的公开 API」，
里面常常混着 ``read_json`` / ``write_json_atomic`` 这类任意路径 I/O，
按它放行等于把文件系统也交出去。

两种写法等价，可以混用：

    __safe__ = ["Bundle", "Chapter"]      # 手写名单

    @safe                                 # 单个对象打标，自动登记进 __safe__
    def check_meta(...): ...

标记只表示「这个对象本身不提供越权能力」；它持有的参数、属性仍要在
运行期过 ``_getattr_`` 的逃逸黑名单。
"""
from __future__ import annotations

import sys
from typing import Any

#: 对象上的布尔标记，``sandbox.safe`` 装饰器写入。
SAFE_ATTR = "__sandbox_safe__"
#: 模块级安全名字列表的名字。
SAFE_LIST = "__safe__"

__all__ = ["SAFE_ATTR", "SAFE_LIST", "is_safe", "safe", "safe_names"]


def safe(obj: Any) -> Any:
    """把对象标记为沙箱可见，并登记到所属模块的 ``__safe__``；返回原对象。

    直接当装饰器用（``@safe``）。模块对象、内建对象上写不了属性时只返回
    原对象，不报错——标记是给人看的白名单，失败不该让导入崩掉。
    """
    try:
        setattr(obj, SAFE_ATTR, True)
    except (AttributeError, TypeError):
        pass
    name = getattr(obj, "__name__", None)
    module_name = getattr(obj, "__module__", None)
    module = sys.modules.get(module_name) if isinstance(module_name, str) else None
    if module is not None and isinstance(name, str):
        names = module.__dict__.get(SAFE_LIST)
        if not isinstance(names, list):
            names = []
            module.__dict__[SAFE_LIST] = names
        if name not in names:
            names.append(name)
    return obj


def is_safe(obj: Any) -> bool:
    """对象是否被 ``@safe`` 标记过。"""
    return bool(getattr(obj, SAFE_ATTR, False))


def safe_names(module: Any) -> list[str]:
    """读模块的 ``__safe__`` 名单（缺失或形态不对时返回空列表）。"""
    names = getattr(module, SAFE_LIST, None)
    if not isinstance(names, (list, tuple)):
        return []
    return [name for name in names if isinstance(name, str)]
