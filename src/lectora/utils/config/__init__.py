# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""声明式配置：一张表 → 适配 / 校验 / 快照 / 问题清单。

用法（域侧只写表与一个 schema 实例）::

    # structure.py
    FIELDS = {"log": {"level": Field(STR, "INFO", description="…")}}

    # schema.py
    schema = ConfigSchema(FIELDS)

    # 调用方
    problems, snapshot = schema.load(raw, overrides, root=project_root)

快照的静态类型由生成的 ``schema.pyi`` 绑定（``schema: Final[ConfigSchema[X]]``），
运行期是 :class:`types.SimpleNamespace`。
"""
from __future__ import annotations

from .adapters import (BOOL, BOOL_OPT, BOOL_STRICT, FLOAT, INT, JSON, PATH,
                       PATH_LIST, PATH_OPT, STR, STR_OPT, BoolType, FloatType,
                       IntType, JsonType, OptionalType, PathListType, PathType,
                       StrType, ValueType, to_bool)
from .errors import AdaptFallback
from .fields import Field, attr_name, iter_fields, lookup, split_key
from .problem import Problem, render_problems
from .schema import ConfigSchema

__all__ = [
    # 表与字段
    "Field", "ConfigSchema", "split_key", "attr_name", "iter_fields", "lookup",
    # 适配器
    "ValueType", "StrType", "IntType", "FloatType", "BoolType", "JsonType",
    "PathType", "PathListType", "OptionalType",
    "STR", "INT", "FLOAT", "BOOL", "BOOL_STRICT", "BOOL_OPT", "JSON",
    "PATH", "PATH_OPT", "PATH_LIST", "STR_OPT", "to_bool",
    # 诊断
    "Problem", "render_problems", "AdaptFallback",
]
