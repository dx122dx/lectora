# -*- coding: utf-8 -*-
"""CLI 组件：``session.get[CliComponent]()`` 的装配点（身份注入）。

命令树本身在 :mod:`.api` 与 ``commands/``；本模块只把 ``acquire_token`` 派生的
管理身份交给根节点。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.components import security
from lectora.components.catalog.views import FormatsComponent, SourcesComponent
from lectora.components.content.library import LibraryComponent
from lectora.components.config.component import ConfigComponent
from lectora.components.module.registry import ModulesComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.pipeline.state import PipelineComponent
from lectora.components.plugin.registry import PluginRegistryComponent
from lectora.components.resource.uri import UriRegistryComponent
from lectora.components.security import SecurityComponent
from lectora.components.task.manager import TaskComponent
from lectora.core.session import SessionError, marks
from lectora.typecheck import FreeDict

from .api import Cli

if TYPE_CHECKING:
    from lectora.components.security import Token
    from lectora.core.session import Session

#: CLI 的**管理身份**权限：CLI 是进程所有者，要覆盖任意源 / 脚本 / 导出模块
#: 声明的权限，因此能力与 ROOT 等价。
CLI_PERMISSIONS = ("*://**",)


@marks.component("cli")
@security.acquire_token(CLI_PERMISSIONS)
@marks.dependencies(
    ConfigComponent, PathsComponent, SecurityComponent, UriRegistryComponent,
    ModulesComponent, PluginRegistryComponent, TaskComponent,
    PipelineComponent, SourcesComponent, FormatsComponent, LibraryComponent)
class CliComponent(marks.Component[Cli]):
    """``session.get[CliComponent]()``：命令树根的装配点。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: "Token | None" = None) -> None:
        if token is None:
            raise SessionError("cli 组件缺少令牌")
        self.value: Cli = Cli(token)


__all__ = ["CLI_PERMISSIONS", "CliComponent"]
