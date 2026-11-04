# -*- coding: utf-8 -*-
"""Session 组件的注册清单（入口职责）。

``Session`` 本体不导入任何组件（否则 ``core`` 反向依赖上层）。因此由入口
负责这一步 —— 加一个运行期资源 = 在这里加一行 import。
"""
from lectora.components.cli import CliComponent  # noqa: F401
from lectora.components.config.component import ConfigComponent  # noqa: F401
from lectora.components.content.library import LibraryComponent  # noqa: F401
from lectora.components.module.registry import ModulesComponent  # noqa: F401
from lectora.components.paths.component import PathsComponent  # noqa: F401
from lectora.components.pipeline.state import PipelineComponent  # noqa: F401
from lectora.components.plugin.registry import PluginRegistryComponent  # noqa: F401
from lectora.components.plugin.view import PluginViewComponent  # noqa: F401
from lectora.components.resource.uri import UriRegistryComponent  # noqa: F401
from lectora.components.catalog.views import FormatsComponent, SourcesComponent  # noqa: F401
from lectora.components.security import SecurityComponent  # noqa: F401
from lectora.components.task.manager import TaskComponent  # noqa: F401

__all__: list[str] = []
