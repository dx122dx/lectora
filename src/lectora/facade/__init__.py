# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""对外公开 API：``Facade`` 及其失败契约。

稳定契约 = 本包导出的 ``Facade`` 与子域方法、``FacadeError`` 异常族；
内部 URI 语法是实现细节，只有 :meth:`Facade.invoke` 直接暴露它，且明确
不保证长期稳定。

用法::

    from lectora.facade import Facade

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
