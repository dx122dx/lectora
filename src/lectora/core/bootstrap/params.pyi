# -*- coding: utf-8 -*-
"""由 tools/gen_session_stub.py 自动维护：ComponentParams 的字段类型。"""
from types import SimpleNamespace

from lectora.config.component import ConfigParams

class ComponentParams(SimpleNamespace):
    config: ConfigParams
