# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""resource 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict

from .uri import UriRegistry

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("uri_registry")
class UriRegistryComponent(Component[UriRegistry]):
    """Session 的 URI 注册表（``session.get[UriRegistryComponent]()``）。

    内置 runner × origin 矩阵在构造时注册；runner 实现经函数体内导入，
    避免 ``uri`` ↔ ``runners`` 的模块级循环。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        from .runners import register_builtin_runners

        self.session: "Session" = session
        registry = UriRegistry()
        register_builtin_runners(registry)
        self.value: UriRegistry = registry


__all__ = ["UriRegistryComponent"]
