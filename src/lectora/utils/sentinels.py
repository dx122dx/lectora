# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""全局哨兵值。

- ``UNSET``：还没设置（没给 / 惰性缓存没建）——该去算一个值出来。
- ``MISSING``：查过了，不存在（键 / 路径不在）——该回落默认。

约定：

- 比较只能用 ``is`` / ``is not``；哨兵是**真值**，不能靠假值判断；
- 两枚同属一个 ``sentinel`` 类，类型上区分不了，只能靠语义 + ``is``；
- 只用本模块的这两个对象（``Sentinel`` 不按名字驻留，重造的不是同一个）；
  类型注解直接写 PEP 661 风格 ``int | UNSET``。

注意：PEP 661 仍是 Draft，``typing_extensions.Sentinel`` 属实验性 API——
本模块是唯一替换点。已知边界：可 pickle 且反序列化后仍是同一对象；模块
重载会造出新对象（不保证重载后的同一性）。详见 ``tests/test_sentinels.py``。
"""
from __future__ import annotations

from typing_extensions import Sentinel

#: 还没设置。
UNSET = Sentinel("UNSET")

#: 查过了，不存在。
MISSING = Sentinel("MISSING")

__all__ = ["UNSET", "MISSING"]
