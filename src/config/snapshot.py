# -*- coding: utf-8 -*-
"""配置快照的构建：结构映射与路径 → 属性名。

结构只由 ``FIELDS`` 决定：段名 ``-`` → ``_``，叶子取自「路径 → 已适配值」
表。运行时是 :class:`types.SimpleNamespace`，静态类型由同目录下生成的
``snapshot.pyi`` 提供。
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from .fields import FIELDS


def _build_node(table: dict, values: dict[tuple[str, ...], Any],
                prefix: tuple[str, ...]) -> SimpleNamespace:
    node = SimpleNamespace()
    for key, value in table.items():
        attr = key.replace("-", "_")
        path = prefix + (key,)
        if isinstance(value, dict):
            setattr(node, attr, _build_node(value, values, path))
        else:
            setattr(node, attr, values[path])
    return node


def build_snapshot(values: dict[tuple[str, ...], Any]) -> SimpleNamespace:
    """按 FIELDS 结构把「路径 → 已适配值」组装成嵌套命名空间。

    快照是配置值的**唯一存储**：值不做拷贝，取用方直接读到适配后的对象。
    """
    return _build_node(FIELDS, values, ())


__all__ = ["build_snapshot"]
