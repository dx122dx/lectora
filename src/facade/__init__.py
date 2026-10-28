# -*- coding: utf-8 -*-
"""对外公开 API：``Facade`` 及其失败契约。

稳定契约 = 本包导出的 ``Facade`` 与子域方法、``FacadeError`` 异常族；
内部 URI 语法是实现细节，只有 :meth:`Facade.invoke` 直接暴露它，且明确
不保证长期稳定。

用法::

    from src.facade import Facade

    facade = Facade(token)
    chapter = facade.content.read("Halu/1001/0001")
    formats = facade.config.formats()
"""
from __future__ import annotations

from .errors import (FacadeBusy, FacadeError, FacadeInternal, FacadeMalformed,
                     FacadeNotFound, FacadeUnauthenticated, FacadeUnauthorized,
                     FacadeUnsupported)
from .facade import Facade

__all__ = [
    "Facade",
    "FacadeError", "FacadeUnauthenticated", "FacadeUnauthorized",
    "FacadeNotFound", "FacadeMalformed", "FacadeUnsupported",
    "FacadeInternal", "FacadeBusy",
]

#: 沙箱可见：只给异常类。``Facade`` 本身不下发——插件拿到的实例由
#: ``ctx.reader`` 注入，不需要自己构造门面。
__safe__ = [
    "FacadeError", "FacadeUnauthenticated", "FacadeUnauthorized",
    "FacadeNotFound", "FacadeMalformed", "FacadeUnsupported",
    "FacadeInternal", "FacadeBusy",
]
