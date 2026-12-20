# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""pipeline 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.components.paths.component import PathsComponent
from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict

from .state import Pipeline

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("pipeline")
@marks.dependencies(PathsComponent)
class PipelineComponent(Component[Pipeline]):
    """``session.get[PipelineComponent]()``：覆盖表与占位符 pipeline 名的缓存宿主。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        paths = session.get[PathsComponent]()
        self.value: Pipeline = Pipeline(paths.overrides_dir, paths.lock_dir)


__all__ = ["PipelineComponent"]
