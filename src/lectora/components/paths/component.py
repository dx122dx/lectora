# -*- coding: utf-8 -*-
"""目录布局组件：从引导期与配置快照派生，首次访问才构建。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.core.session import marks, register
from lectora.typecheck import FreeDict
from .layout import Paths

if TYPE_CHECKING:
    from lectora.core.session import Session


@register
@marks.component("paths", "Paths")
@marks.stub_import(["from lectora.components.paths.layout import Paths"])
class PathsComponent:
    """``session.paths``：目录布局的唯一拼写处。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        self.value: Paths = Paths.from_boot(session.boot,
                                            session.config.snapshot)


__all__ = ["PathsComponent"]
