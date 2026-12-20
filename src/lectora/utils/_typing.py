# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
from typing import TypeAlias, TypedDict


class _TypeDictClazz(TypedDict): ...


TypedDictType: TypeAlias = type[_TypeDictClazz]

__all__ = [
    "TypedDictType"
]

del _TypeDictClazz