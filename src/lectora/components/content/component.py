# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""content 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.components.config.component import ConfigComponent
from lectora.components.module.component import ModulesComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.resource.permissions import PLACEHOLDER_PERMISSIONS
from lectora.components.resource.component import UriRegistryComponent
from lectora.components.security.component import (SecurityComponent,
                                                   acquire_token)
from lectora.components.task.component import TaskComponent
from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict
from lectora.utils.console import get_logger

from .library import Library

if TYPE_CHECKING:
    from lectora.core.session import Session
    from lectora.components.security import TokenLike


@marks.component("library")
@acquire_token(PLACEHOLDER_PERMISSIONS)
@marks.dependencies(
    ConfigComponent, TaskComponent, UriRegistryComponent, PathsComponent,
    ModulesComponent, SecurityComponent)
class LibraryComponent(Component[Library]):
    """内容库（``session.get[LibraryComponent]()``）：VFS / AssetStore / 占位符执行器。

    ``token`` 由注册器按 :data:`PLACEHOLDER_PERMISSIONS` 派生后注入 —— 它是
    占位符流水线的装配输入，不是身份入口（身份是调用链级的）。
    """

    def __init__(self, session: "Session", params: FreeDict, *,
                 token: "TokenLike | None" = None) -> None:
        from functools import partial

        from lectora.components.pipeline.placeholder import run_placeholder

        self.session: "Session" = session
        self._legacy_warned: bool = False
        config = session.get[ConfigComponent]()
        tasks = session.get[TaskComponent]()
        uri_registry = session.get[UriRegistryComponent]()
        paths = session.get[PathsComponent]()
        modules = session.get[ModulesComponent]()
        self.value: Library = Library(
            config,
            placeholder_factory=lambda vfs: partial(
                run_placeholder, vfs=vfs, tasks=tasks,
                registry=uri_registry,
                data_dir=paths.data_dir,
                lock_dir=paths.lock_dir,
                modules=modules, token=token),
            uri_registry=uri_registry,
        )
        # AssetStore 不在组件表里，绑定由创建点负责（进度窗口要用 TaskComponent）
        self.value.asset_store.bind(session)
        self._warn_legacy_exports()

    def _warn_legacy_exports(self) -> None:
        """旧导出目录提醒（每个 Session 只报一次）。"""
        if self._legacy_warned:
            return
        self._legacy_warned = True
        paths = self.session.get[PathsComponent]()
        legacy = paths.project_root / "exports"
        if legacy.is_dir():
            get_logger("core.session").info(
                "检测到旧导出目录 %s；已改用 %s，可手动删除旧目录",
                legacy, paths.tasks_dir / "product")

    def cleanup(self) -> None:
        self.value.close()


__all__ = ["LibraryComponent"]
