# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""快照构建：表结构 + 「路径 → 已适配值」→ 命名空间。

结构只由表决定：嵌套表产出嵌套命名空间，扁平点分键表产出扁平命名空间；
两种情况下属性名都是键路径把 ``.`` / ``-`` 归一成 ``_``。
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from .fields import ConfigTable, attr_name, split_key


def build_node(table: ConfigTable, values: dict[tuple[str, ...], object],
               prefix: tuple[str, ...] = ()) -> SimpleNamespace:
    node = SimpleNamespace()
    for key, value in table.items():
        attr = attr_name(key)
        path = split_key(".".join(prefix + (key,)))
        if isinstance(value, dict):
            setattr(node, attr, build_node(value, values, path))
        else:
            setattr(node, attr, values[path])
    return node


__all__ = ["build_node"]
