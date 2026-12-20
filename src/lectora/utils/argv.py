# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""argv 的通用切分：首个裸 ``--`` 之前 / 之后。

引导层据此把尾段原样留给命令（``-c`` / ``-D`` 不再解析），命令层据此取出
同一份尾段 —— 两处必须是同一份实现，否则分隔符语义会漂移。
"""
from __future__ import annotations

from typing import Optional, Sequence

TERMINATOR = "--"


def split_terminator(
        argv: Sequence[str]) -> tuple[list[str], Optional[list[str]]]:
    """按首个裸 ``--`` 切分：``(头段, 尾段)``；没写分隔符时尾段为 ``None``。

    只认**首个**分隔符：其后出现的 ``--`` 属于尾段内容，原样保留。
    """
    items = list(argv)
    if TERMINATOR not in items:
        return items, None
    i = items.index(TERMINATOR)
    return items[:i], items[i + 1:]


__all__ = ["TERMINATOR", "split_terminator"]
