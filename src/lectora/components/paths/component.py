# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""目录布局组件：从引导期与配置快照派生，首次访问才构建。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.components.config.component import ConfigComponent
from lectora.core.session import marks
from lectora.typecheck import FreeDict
from .layout import Paths

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("paths")
@marks.dependencies(ConfigComponent)
class PathsComponent(marks.Component[Paths]):
    """``session.get[PathsComponent]()``：目录布局的唯一拼写处。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        self.value: Paths = Paths.from_boot(
            session.boot, session.get[ConfigComponent]().snapshot)


__all__ = ["PathsComponent"]
