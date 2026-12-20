# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""通用注册域：``ns:bare`` 键 → 值，单值 / 多值两种形态。

域只负责「键的规范化、存取、快照、通配匹配」，载荷类型由 ``T`` 决定：模块、
bundle、贡献项、标签都复用它；规则（默认命名空间、冲突策略、是否多值）由构造
参数给出。

域**不**承担的事，写在这里避免后来者加开关：

- 生命周期：谁持有域（进程级单例 / 运行期环境 / 命令内临时）由宿主决定；
- 惰性实例化：域存「注册项」，何时变成对象是消费方的事（模块表存 import 路径）；
- 派生索引：当前没有使用者，等出现第二个域需要维护附加数据时再加钩子；
- 并发保护：写入发生在加载期（单线程）或命令内，需要锁的场景自己包。
"""
from __future__ import annotations

from typing import Any, Generic, Iterable, Optional, TypeVar, cast

from .identifier import BUILTIN_NAMESPACE, Identifier, match_names

T = TypeVar("T")

#: 单值域在键已存在时的两种处理方式。
ON_CONFLICT = ("replace", "error")


class RegistryDomain(Generic[T]):
    """``{namespace: {bare: 值}}`` 的登记与查询。

    ``multi=True`` 时同一键存列表（登记去重、读取返回副本）；``False`` 时存单值，
    键已存在的行为由 ``on_conflict`` 决定。
    """

    def __init__(self, name: str, *, multi: bool = False,
                 on_conflict: str = "replace",
                 default_namespace: str = BUILTIN_NAMESPACE) -> None:
        if on_conflict not in ON_CONFLICT:
            raise ValueError(
                f"on_conflict 只能是 {' / '.join(ON_CONFLICT)}：{on_conflict!r}")
        self.name: str = name
        self.multi: bool = multi
        self.on_conflict: str = on_conflict
        self.default_namespace: str = default_namespace
        self._items: dict[str, dict[str, Any]] = {}

    # ---- 键 ---- #

    def _key(self, key: "Identifier | str") -> Identifier:
        """规范化键：裸名按 ``default_namespace`` 补齐。"""
        ident = (key if isinstance(key, Identifier)
                 else Identifier.parse(str(key),
                                       default_namespace=self.default_namespace))
        return ident.with_namespace(self.default_namespace) if ident.is_bare \
            else ident

    # ---- 写 ---- #

    def register(self, key: "Identifier | str", value: T) -> None:
        ident = self._key(key)
        bucket = self._items.setdefault(ident.namespace, {})
        if self.multi:
            values = cast("list[T]", bucket.get(ident.name) or [])
            if value not in values:
                values.append(value)
            bucket[ident.name] = values
            return
        if ident.name in bucket and self.on_conflict == "error":
            raise ValueError(f"{self.name} 域已存在：{ident.qualified}")
        bucket[ident.name] = value

    def unregister(self, key: "Identifier | str") -> bool:
        ident = self._key(key)
        bucket = self._items.get(ident.namespace)
        if not bucket or ident.name not in bucket:
            return False
        del bucket[ident.name]
        if not bucket:
            del self._items[ident.namespace]
        return True

    def clear(self, namespace: Optional[str] = None) -> None:
        """清空全部，或只清某个命名空间。"""
        if namespace is None:
            self._items.clear()
        else:
            self._items.pop(namespace, None)

    # ---- 读 ---- #

    def get(self, key: "Identifier | str") -> "T | list[T] | None":
        """单值域返回值或 ``None``；多值域返回列表副本（未登记 = 空列表）。"""
        ident = self._key(key)
        bucket = self._items.get(ident.namespace)
        if not bucket or ident.name not in bucket:
            return [] if self.multi else None
        value = bucket[ident.name]
        if self.multi:
            return list(cast("list[T]", value))
        return cast(T, value)

    def has(self, key: "Identifier | str") -> bool:
        ident = self._key(key)
        return ident.name in (self._items.get(ident.namespace) or {})

    def keys(self) -> list[Identifier]:
        """全部键，按 ``(ns, bare)`` 稳定排序。"""
        return [Identifier(ns, bare)
                for ns in sorted(self._items)
                for bare in sorted(self._items[ns])]

    def items(self) -> list[tuple[Identifier, Any]]:
        """``(键, 值)`` 列表；多值域的值是副本。"""
        out: list[tuple[Identifier, Any]] = []
        for ident in self.keys():
            value = (self._items[ident.namespace] or {})[ident.name]
            out.append((ident, list(cast("list[T]", value)) if self.multi
                        else value))
        return out

    def table(self) -> dict[str, dict[str, Any]]:
        """``{ns: {bare: 值}}`` 快照（交 ``identifier.resolve`` 下钻）。"""
        return {ns: {bare: (list(cast("list[T]", value)) if self.multi
                            else value)
                     for bare, value in bucket.items()}
                for ns, bucket in self._items.items()}

    def match(self, patterns: Optional[Iterable[str]]) -> list[Identifier]:
        """按五形态匹配**键**（``*`` / ``ns:*`` / ``*:bare`` / ``ns:bare`` / 裸名）。

        语义与覆盖表同一套（``lectora.utils.identifier.match_names``）；未命中不抛错，
        由调用方决定提示方式。
        """
        hits, _reason = match_names(patterns, [k.qualified for k in self.keys()])
        return [Identifier.parse(h) for h in hits]

    # ---- 杂项 ---- #

    def __len__(self) -> int:
        return sum(len(bucket) for bucket in self._items.values())

    def __contains__(self, key: "Identifier | str") -> bool:
        return self.has(key)

    def __repr__(self) -> str:      # pragma: no cover - 调试输出
        return (f"RegistryDomain({self.name!r}, multi={self.multi}, "
                f"on_conflict={self.on_conflict!r}, n={len(self)})")


__all__ = ["RegistryDomain", "ON_CONFLICT"]
