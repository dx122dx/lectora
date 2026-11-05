# -*- coding: utf-8 -*-
"""由 tools/gen_session_stub.py 自动维护：ComponentParams 的字段类型。"""
from types import SimpleNamespace

from lectora.components.cli.component import CliParams
from lectora.components.config.component import ConfigParams
from lectora.components.plugin.view import PluginViewParams

class ComponentParams(SimpleNamespace):
    cli: CliParams
    config: ConfigParams
    plugin_view: PluginViewParams
