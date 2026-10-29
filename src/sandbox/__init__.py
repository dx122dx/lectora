# -*- coding: utf-8 -*-
"""沙箱：调试控制台与插件共用的受限执行环境。

分成四块，互相不绕：

- :mod:`src.sandbox.marks`      模块用 ``__safe__`` / ``@safe`` 声明哪些名字可交给沙箱
- :mod:`src.sandbox.policy`     编译期策略：放宽到能跑插件，仍拒越界语法
- :mod:`src.sandbox.namespace`  运行期守卫：受限内建 + 属性逃逸黑名单
- :mod:`src.sandbox.imports`    受限 ``__import__``：只认名单里的模块

``server.debug.proxied`` 与 ``sandbox.proxied`` 共用这套实现。
"""
from __future__ import annotations

from .imports import SandboxImporter
from .marks import SAFE_ATTR, SAFE_LIST, is_safe, safe, safe_names
from .namespace import build_namespace, safe_getattr
from .policy import SandboxPolicy, compile_module

#: 展示给用户的能力边界说明。沙箱收窄的是「能拿到什么」，不是虚拟机级隔离：
#: 名单里的模块本身是真实对象，越权能力随之一并交出，因此不能当作安全承诺。
BOUNDARY_NOTICE = (
    "沙箱只限制可导入的模块与可拿到的对象，不是隔离环境，"
    "不提供安全保障；是否信任请自行判断。")

__all__ = [
    "BOUNDARY_NOTICE", "SAFE_ATTR", "SAFE_LIST", "SandboxImporter",
    "SandboxPolicy", "build_namespace", "compile_module", "is_safe", "safe",
    "safe_getattr", "safe_names",
]
