# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Session 级贡献域：Kind 注册表 + 各类别贡献记录。

- Kind 是带命名空间的 :class:`Identifier`，按统一省略规则解析；
- 记录按规范 Kind 标识分域，读侧返回快照、``(ns, bare)`` 稳定排序；
- 写入受归属作用域约束：插件加载期只能写自身命名空间，无作用域只允许
  ``lectora`` 命名空间；
- 插件加载期的变更登记撤销日志，失败时整体回滚（Kind、记录）。
"""
from __future__ import annotations

import contextvars
import threading
from contextlib import contextmanager
from typing import Any, Callable, Generator, Optional

from lectora.typecheck import FreeDict
from lectora.utils.console import get_logger
from lectora.utils.identifier import (BUILTIN_NAMESPACE, Identifier,
                                      IdentifierError)
from lectora.utils.identifier import resolve as resolve_ident
from lectora.utils.registry_domain import RegistryDomain

from .contribution import Contribution
from .kind import ContributionKind

_log = get_logger("contribution.registry")


class _Journal:
    """一次插件加载期间的撤销日志（按写入逆序回滚）。"""

    def __init__(self) -> None:
        self._undo: list[Callable[[], None]] = []

    def record(self, undo: Callable[[], None]) -> None:
        self._undo.append(undo)

    def rollback(self) -> None:
        while self._undo:
            undo = self._undo.pop()
            try:
                undo()
            except Exception as e:  # noqa: BLE001 —— 逐项兜底
                _log.warning("贡献回滚项失败：%s", e)


class Contributions:
    """贡献 Kind 与贡献记录的会话级登记表。"""

    def __init__(self) -> None:
        self._kinds: dict[Identifier, ContributionKind] = {}
        self._domains: dict[Identifier, RegistryDomain[Contribution]] = {}
        self._owner: contextvars.ContextVar[Optional[str]] = \
            contextvars.ContextVar(f"lectora.contrib.owner.{id(self)}",
                                   default=None)
        self._journal: Optional[_Journal] = None
        #: 事务已提交的归属方（同一 Session 内重复加载不重复登记）
        self._committed: set[str] = set()
        self._builtins_loaded: bool = False
        self._builtins_loading: bool = False
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ #
    # 归属作用域 / 事务
    # ------------------------------------------------------------------ #

    @contextmanager
    def transaction(self, owner: str) -> Generator["Contributions", None, None]:
        """进入 ``owner`` 的插件注册作用域并记录可回滚变更。"""
        name = str(owner or "").strip()
        if not name:
            raise ValueError("贡献作用域必须指定 owner 命名空间")
        with self._lock:
            if self._journal is not None:
                raise RuntimeError("不支持嵌套的贡献事务")
            journal = _Journal()
            self._journal = journal
        token = self._owner.set(name)
        try:
            yield self
        except BaseException:
            try:
                journal.rollback()
            finally:
                with self._lock:
                    self._journal = None
                self._owner.reset(token)
            raise
        else:
            with self._lock:
                self._journal = None
                self._committed.add(name)
            self._owner.reset(token)

    def is_committed(self, owner: str) -> bool:
        """该归属方是否已有成功提交的注册事务。"""
        return str(owner or "") in self._committed

    def _active_owner(self) -> str:
        return self._owner.get() or BUILTIN_NAMESPACE

    def _check_owner(self, namespace: str, what: str) -> None:
        owner = self._active_owner()
        if namespace != owner:
            raise ValueError(
                f"{what}命名空间 {namespace!r} 与当前归属 {owner!r} 不一致")

    def _record_undo(self, undo: Callable[[], None]) -> None:
        if self._journal is not None:
            self._journal.record(undo)

    # ------------------------------------------------------------------ #
    # Kind 注册 / 解析
    # ------------------------------------------------------------------ #

    def register_kind(self, kind: ContributionKind) -> ContributionKind:
        """登记一个 Kind；归属必须是当前作用域命名空间，重复标识报错。"""
        if not isinstance(kind, ContributionKind):
            raise TypeError(f"{kind!r} 不是 ContributionKind")
        self._check_owner(kind.id.namespace, "Kind ")
        self._add_kind(kind, journal=True)
        return kind

    def register_builtin_kind(self, kind: ContributionKind) -> ContributionKind:
        """内核启动期登记内置 Kind（只允许 ``lectora`` 命名空间，不入撤销日志）。"""
        if not isinstance(kind, ContributionKind):
            raise TypeError(f"{kind!r} 不是 ContributionKind")
        if kind.id.namespace != BUILTIN_NAMESPACE:
            raise ValueError(
                f"内置 Kind 必须属于 {BUILTIN_NAMESPACE} 命名空间：{kind.id}")
        self._add_kind(kind, journal=False)
        return kind

    def _add_kind(self, kind: ContributionKind, *, journal: bool) -> None:
        kid = kind.id
        if kid in self._kinds:
            raise ValueError(f"Kind 重复注册：{kid.qualified}")
        self._kinds[kid] = kind
        if journal:
            def undo(key: Identifier = kid) -> None:
                self._kinds.pop(key, None)
            self._record_undo(undo)
        _log.debug("register_kind id=%s", kid.qualified)

    def _kind_tables(self) -> dict[str, dict[str, ContributionKind]]:
        tables: dict[str, dict[str, ContributionKind]] = {}
        for kid, kind in self._kinds.items():
            tables.setdefault(kid.namespace, {})[kid.name] = kind
        return tables

    def resolve_kind(self, spec: "Identifier | str") -> ContributionKind:
        """按 ``ns:name`` / 省略命名空间规则解析已注册 Kind。"""
        return resolve_ident(spec, self._kind_tables())

    def has_kind(self, spec: "Identifier | str") -> bool:
        try:
            self.resolve_kind(spec)
        except (IdentifierError, ValueError):
            return False
        return True

    def kind_ids(self) -> tuple[Identifier, ...]:
        """全部已注册 Kind 的规范标识（字典序）。"""
        return tuple(sorted(self._kinds, key=lambda k: (k.namespace, k.name)))

    def registered_kinds(self) -> tuple[ContributionKind, ...]:
        return tuple(self._kinds[k] for k in self.kind_ids())

    def overlay_kind_ids(self) -> tuple[Identifier, ...]:
        """允许出现在本地覆盖层的 Kind 标识。"""
        return tuple(k for k in self.kind_ids() if self._kinds[k].overlay_safe)

    # ------------------------------------------------------------------ #
    # 内置模块贡献（按需惰性加载）
    # ------------------------------------------------------------------ #

    def _ensure_builtins(self) -> None:
        if self._builtins_loaded or self._builtins_loading:
            return
        self._builtins_loading = True
        try:
            from .builtins import load_builtin_contributions

            load_builtin_contributions(self)
        except BaseException:
            self._builtins_loading = False
            raise
        self._builtins_loaded = True
        self._builtins_loading = False

    def add_builtin_contribution(self, c: Contribution) -> None:
        """内核内置静态记录（不受插件作用域/撤销日志约束）。"""
        if c.kind not in self._kinds:
            raise RuntimeError(f"内置贡献的 Kind 未注册：{c.kind.qualified}")
        domain = self._domain_for(c.kind)
        domain.register(c.ident, c)

    def _domain_for(self, kind: Identifier) -> RegistryDomain[Contribution]:
        domain = self._domains.get(kind)
        if domain is None:
            domain = RegistryDomain(kind.qualified)
            self._domains[kind] = domain
        return domain

    # ------------------------------------------------------------------ #
    # 记录写
    # ------------------------------------------------------------------ #

    def contribute(self, kind: "Identifier | str", ident: "Identifier | str",
                   data: Any, *,
                   name: str = "",
                   description: str = "",
                   source: str = "",
                   extra: Optional[FreeDict] = None) -> Contribution:
        """登记一件贡献；非唯一 Kind 同标识后写覆盖先写。"""
        self._ensure_builtins()
        kind_def = self.resolve_kind(kind)
        if isinstance(ident, str):
            ident = Identifier.parse(ident)
        elif not isinstance(ident, Identifier):
            raise TypeError(f"贡献标识必须是 Identifier 或字符串：{ident!r}")
        self._check_owner(ident.namespace, "贡献")
        if kind_def.validate_payload is not None:
            kind_def.validate_payload(data)
        domain = self._domain_for(kind_def.id)
        if kind_def.unique and domain.has(ident):
            raise ValueError(
                f"{kind_def.id.qualified} 贡献重复：{ident.qualified}")
        item = Contribution(
            kind=kind_def.id, ident=ident, data=data, name=name,
            description=description, source=source, extra=dict(extra or {}))
        previous = domain.get(ident)
        domain.register(ident, item)

        def _restore(key: Identifier = ident, old: Any = previous,
                     target: RegistryDomain[Contribution] = domain) -> None:
            if old is None:
                target.unregister(key)
            else:
                target.register(key, old)

        self._record_undo(_restore)
        _log.debug("contribute kind=%s ident=%s source=%s",
                   kind_def.id.qualified, ident.qualified, source or "-")
        return item

    # ------------------------------------------------------------------ #
    # 记录读（快照）
    # ------------------------------------------------------------------ #

    def resolve(self, kind: "Identifier | str",
                spec: "Identifier | str") -> Contribution:
        self._ensure_builtins()
        kind_def = self.resolve_kind(kind)
        domain = self._domains.get(kind_def.id)
        tables = domain.table() if domain is not None else {}
        return resolve_ident(spec, tables)

    def has(self, kind: "Identifier | str",
            spec: "Identifier | str") -> bool:
        try:
            self.resolve(kind, spec)
        except (IdentifierError, ValueError):
            return False
        return True

    def list(self, kind: "Identifier | str", *,
             namespace: Optional[str] = None) -> list[Contribution]:
        self._ensure_builtins()
        kind_def = self.resolve_kind(kind)
        domain = self._domains.get(kind_def.id)
        if domain is None:
            return []
        return [c for ident, c in domain.items()
                if namespace is None or ident.namespace == namespace]

    def kinds(self) -> tuple[Identifier, ...]:
        """已有记录的 Kind 标识（字典序）。"""
        self._ensure_builtins()
        return tuple(sorted((k for k, d in self._domains.items() if len(d)),
                            key=lambda k: (k.namespace, k.name)))

    def tables(self, kind: "Identifier | str"
               ) -> dict[str, dict[str, Contribution]]:
        self._ensure_builtins()
        kind_def = self.resolve_kind(kind)
        domain = self._domains.get(kind_def.id)
        return domain.table() if domain is not None else {}

    def data_tables(self, kind: "Identifier | str") -> dict[str, FreeDict]:
        tables = self.tables(kind)
        return {ns: {bare: c.data for bare, c in items.items()}
                for ns, items in tables.items()}

    def view_data(self, kind: "Identifier | str",
                  data: Any) -> Any:
        """按 Kind 契约把载荷转成对外视图。"""
        return self.resolve_kind(kind).to_view(data)


__all__ = ["Contributions"]
