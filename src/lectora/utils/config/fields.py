# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""字段元数据与表遍历。

表用**嵌套字典**表达层级，也可以在扁平表里用点分键直接写层级
（``{"log.level": Field(...)}``）——两种写法在扁平化后等价。

每个叶子是一个 :class:`Field`，只描述该配置项的元数据（类型 / 默认值 /
说明 / 校验）。字段的唯一标识是它在表里的**键路径**；``Field`` 上不重复
携带任何名称，属性名由键派生（``.`` 与 ``-`` → ``_``）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional, TypeAlias

from ...typecheck import FreeDict
from ..sentinels import MISSING
from .adapters import ValueType


@dataclass(frozen=True)
class Field:
    """单个配置项的元数据。

    不含 key / name——两者都由它在表里的位置（键路径）决定。
    """

    type: ValueType                 # 类型适配器（负责类型转换）
    default: Any = None
    description: str = ""
    # 取值校验 / 归一：入参为适配后的值（None 跳过），返回替换值，非法抛 AdaptFallback
    validator: Optional[Callable[[Any], Any]] = None


ConfigTable: TypeAlias = dict[str, "Field | ConfigTable"]
"""配置表：键 → 子表或字段元数据；层级由嵌套表达。"""


def split_key(s: str) -> tuple[str, ...]:
    """把 ``-c`` / ``-D`` 的 key 字符串拆成 tuple；不拆 ``-``。

    ``"plugin.trusted"``      → ``("plugin", "trusted")``
    ``"export-config"``       → ``("export-config",)``
    ``"export.warm-images"``  → ``("export", "warm-images")``
    """
    return tuple(p for p in str(s or "").split(".") if p)


def attr_name(key: str) -> str:
    """表键 → 快照属性名（``.`` 与 ``-`` 归一成 ``_``）。"""
    return key.replace(".", "_").replace("-", "_")


def iter_fields(
        table: ConfigTable, prefix: tuple[str, ...] = (),
) -> Iterator[tuple[tuple[str, ...], Field]]:
    """按声明顺序产出 ``(键路径, Field)``；点分键按段拆开。"""
    for key, value in table.items():
        if isinstance(value, dict):
            yield from iter_fields(value, prefix + (key,))
        else:
            yield split_key(".".join(prefix + (key,))), value


def lookup(data: FreeDict, path: tuple[str, ...]) -> Any:
    """按 path 从嵌套 dict 取值；缺失返回 ``MISSING``。

    与 ``data.get(k)`` 的区别：显式写入 ``None`` 也视为"命中"（返回 None）。
    """
    cur: Any = data
    for seg in path:
        if not isinstance(cur, dict) or seg not in cur:
            return MISSING
        cur = cur[seg]
    return cur


__all__ = ["Field", "split_key", "attr_name", "iter_fields", "lookup"]
