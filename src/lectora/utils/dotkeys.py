# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""点分键（``a.b.c``）在嵌套 dict 上的读写——配置读写的**唯一实现**。

命令行临时覆盖与配置文件读写共用同一套语义（``a.b=1`` 落到嵌套 dict），
各写一份会在「空段 / 非 dict 中段」这类边界上分叉。
"""
from __future__ import annotations

from typing import Any

from lectora.typecheck import FreeDict

from lectora.utils.sentinels import MISSING


def dot_parts(key: str) -> list[str]:
    parts = [p.strip() for p in str(key or "").split(".") if p.strip()]
    if not parts:
        raise ValueError(f"键为空：{key!r}")
    return parts


def dot_get(data: FreeDict, key: str) -> Any:
    cur: Any = data
    for p in dot_parts(key):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return MISSING
    return cur


def dot_set(data: FreeDict, key: str, value: Any) -> None:
    cur = data
    parts = dot_parts(key)
    for p in parts[:-1]:
        nxt = cur.get(p)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[p] = nxt
        cur = nxt
    cur[parts[-1]] = value


def dot_unset(data: FreeDict, key: str) -> bool:
    cur: Any = data
    parts = dot_parts(key)
    for p in parts[:-1]:
        if not isinstance(cur, dict) or p not in cur:
            return False
        cur = cur[p]
    if isinstance(cur, dict) and parts[-1] in cur:
        del cur[parts[-1]]
        return True
    return False


__all__ = ["dot_parts", "dot_get", "dot_set", "dot_unset"]
