# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""contribution 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict

from .builtins import register_builtin_kinds
from .registry import Contributions

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("contributions")
class ContributionsComponent(Component[Contributions]):
    """Session 的贡献登记表（``session.get[ContributionsComponent]()``）。

    不依赖插件开关：内置 Kind 始终存在；插件只向同一登记表追加 Kind 与记录。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        self.session: "Session" = session
        self.value: Contributions = Contributions()
        register_builtin_kinds(self.value)


__all__ = ["ContributionsComponent"]
