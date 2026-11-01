# 由 tools/gen_session_stub.py 生成，勿手改。
from __future__ import annotations

from ..content.library import Library
from ..module.registry import ModuleRegistry
from ..plugin.registry import PluginRegistry
from ..plugin.view import PluginView
from ..resource.uri import UriRegistry
from ..security import SecurityManager
from ..task import TaskManager
from .catalog import Catalog


class SessionResources:
    security: SecurityManager
    uri_registry: UriRegistry
    plugin_view: PluginView
    plugin_registry: PluginRegistry | None
    modules: ModuleRegistry
    catalog: Catalog
    tasks: TaskManager
    library: Library
