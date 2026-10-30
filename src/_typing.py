from typing import TypeAlias, TypedDict


class _TypeDictClazz(TypedDict): ...


TypedDictType: TypeAlias = type[_TypeDictClazz]

__all__ = [
    "TypedDictType"
]

del _TypeDictClazz