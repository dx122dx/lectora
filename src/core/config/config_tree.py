# -*- coding: utf-8 -*-
"""配置树的构建：结构映射、id → 属性名、快照拷贝。

这些细节只属于本模块；外部（AppConfig / 调用方）只看 ``cfg.tree`` 的
属性访问，静态类型由同目录下生成的 ``config_tree.pyi`` 提供。
"""
from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any, Callable

from .fields import FIELDS, Field


def _build_node(table: dict, reader: Callable[[Field], Any]) -> SimpleNamespace:
    node = SimpleNamespace()
    for key, value in table.items():
        attr = key.replace("-", "_")
        if isinstance(value, dict):
            setattr(node, attr, _build_node(value, reader))
            continue
        leaf = reader(value)
        if isinstance(leaf, (list, dict)):
            leaf = copy.deepcopy(leaf)
        setattr(node, attr, leaf)
    return node


def build_tree(reader: Callable[[Field], Any]) -> SimpleNamespace:
    """按 FIELDS 结构把字段值组装成嵌套命名空间（段名 ``-`` → ``_``）。

    ``reader`` 负责按 ``Field`` 取值；list / dict 值深拷贝，修改快照
    不会回写字段。运行时是 :class:`types.SimpleNamespace`，静态类型
    见 ``config_tree.pyi``。
    """
    return _build_node(FIELDS, reader)


__all__ = ["build_tree"]
