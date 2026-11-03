# -*- coding: utf-8 -*-
"""配置值适配的公开面：实现见 ``lectora.utils.config.adapters``。"""
from __future__ import annotations

from lectora.utils.config.adapters import (BOOL, BOOL_STRICT, FLOAT, INT, JSON,
                                         PATH, PATH_LIST, PATH_OPT, STR,
                                         STR_OPT, BoolType, FloatType, IntType,
                                         JsonType, OptionalType, PathListType,
                                         PathType, StrType, ValueType, to_bool,
                                         _to_path, _to_path_list)

__all__ = [
    "ValueType",
    "StrType", "IntType", "FloatType", "BoolType", "JsonType",
    "PathType", "PathListType", "OptionalType",
    "STR", "INT", "FLOAT", "BOOL", "BOOL_STRICT", "JSON",
    "PATH", "PATH_OPT", "PATH_LIST", "STR_OPT",
    "to_bool",
    "_to_path", "_to_path_list",
]
