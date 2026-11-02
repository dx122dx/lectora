# -*- coding: utf-8 -*-
"""CLI 入口的组件装配：**导入即注册**。

``@field`` 装饰器在模块被导入时把组件写进 ``marks._REGISTRY``，而
``Session`` 本体不导入任何组件（否则 ``core`` 反向依赖上层）。因此由入口
负责这一步 —— 加一个运行期资源 = 在这里加一行 import。
"""
from ..content.library import LibraryComponent  # noqa: F401
from ..core.config.catalog import FormatsComponent, SourcesComponent  # noqa: F401
from ..module.registry import ModulesComponent  # noqa: F401
from ..plugin.registry import PluginRegistryComponent  # noqa: F401
from ..plugin.view import PluginViewComponent  # noqa: F401
from ..resource.uri import UriRegistryComponent  # noqa: F401
from ..security import SecurityComponent  # noqa: F401
from ..task.manager import TaskComponent  # noqa: F401

__all__: list[str] = []
