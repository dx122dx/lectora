# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一的命名空间标识符：``ns:name``。

设计目标：
    - 用一个 dataclass 表达"名称 + 命名空间"；
    - 统一解析（``Identifier.parse``）与查找（``resolve``）语义；
    - 所有需要"带命名空间的名称"的子系统（模块 / 数据源 / bundle
      kind / 导出格式）复用同一套规则。

命名空间约定：
    - ``""``（空）         → 裸名，表示"用户输入未限定"；
    - ``"builtin"``        → 内置；
    - 其它字符串（插件名） → 插件命名空间。

字符表：
    ns / name 各自是一段**限定名段**，统一走
    :func:`lectora.utils.naming.check_name_segment`（字母数字与
    ``-_.~:@-``）；``:`` 只允许作为 ns / name 的**一个**分隔符出现，
    不允许出现在任一段内部。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Optional, TypeVar

from lectora.utils.naming import check_name_segment

T = TypeVar("T")

BUILTIN_NAMESPACE = "builtin"


# --------------------------------------------------------------------------- #
# Identifier
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Identifier:
    """命名空间 + 名称。

    frozen dataclass：可作 dict key、可比较、可 hash。
    """

    namespace: str
    name: str

    def __post_init__(self) -> None:
        if self.namespace:
            if ":" in self.namespace:
                raise ValueError(
                    f"命名空间不能含 ':'：{self.namespace!r}")
            check_name_segment(self.namespace, what="命名空间")
        if ":" in self.name:
            raise ValueError(f"名称不能含 ':'：{self.name!r}")
        check_name_segment(self.name, what="名称")

    # ---- 格式化 ---- #

    def __str__(self) -> str:
        return f"{self.namespace}:{self.name}" if self.namespace else self.name

    def __repr__(self) -> str:
        return f"Identifier({self.namespace!r}, {self.name!r})"

    @property
    def qualified(self) -> str:
        """总是带命名空间的字符串形式（``ns:name``）。"""
        return f"{self.namespace}:{self.name}"

    # ---- 判定 ---- #

    @property
    def is_bare(self) -> bool:
        return not self.namespace

    @property
    def is_builtin(self) -> bool:
        return self.namespace == BUILTIN_NAMESPACE

    # ---- 构造 ---- #

    @classmethod
    def parse(cls, s: str, *, default_namespace: str = "") -> "Identifier":
        """解析 ``ns:name`` 或裸名。

        - 空串 → ``ValueError``；
        - 多于一个 ``:`` → ``ValueError``；
        - ``ns`` / ``name`` 不在限定名字符表内 → ``ValueError``；
        - 无 ``:`` → ``Identifier(default_namespace, s)``。
        """
        s = str(s or "").strip()
        if not s:
            raise ValueError("标识符不能为空")

        if ":" in s:
            ns, _, name = s.partition(":")
            ns, name = ns.strip(), name.strip()
            if not ns or not name:
                raise ValueError(f"标识符格式错误：{s!r}")
            if ":" in name:
                raise ValueError(f"标识符只能含一个 ':'：{s!r}")
            return cls(ns, name)

        return cls(default_namespace, s)

    @classmethod
    def builtin(cls, name: str) -> "Identifier":
        return cls(BUILTIN_NAMESPACE, name)

    def with_namespace(self, ns: str) -> "Identifier":
        return Identifier(ns, self.name)


# --------------------------------------------------------------------------- #
# 错误
# --------------------------------------------------------------------------- #

class IdentifierError(Exception):
    """标识符无法解析。"""


# --------------------------------------------------------------------------- #
# 通用查找
# --------------------------------------------------------------------------- #

def resolve(spec: "Identifier | str",
            tables: Mapping[str, Mapping[str, T]],
            *,
            builtin_ns: str = BUILTIN_NAMESPACE,
            default_namespace: str = "") -> T:
    """从 ``{namespace: {name: obj}}`` 中解析。

    - 显式 ``ns:name``：精确匹配该 namespace；
    - 裸名：``builtin_ns`` 优先；否则在所有其它 namespace 中唯一匹配；
      多个同名 → 抛 ``IdentifierError``；
    - 找不到 → 抛 ``IdentifierError``。
    """
    ident = (spec if isinstance(spec, Identifier)
             else Identifier.parse(spec, default_namespace=default_namespace))

    if not ident.is_bare:
        table = tables.get(ident.namespace)
        if table is None or ident.name not in table:
            raise IdentifierError(f"未找到: {ident}")
        return table[ident.name]

    # 裸名：内置优先
    b = tables.get(builtin_ns) or {}
    if ident.name in b:
        return b[ident.name]

    matches = [(ns, t[ident.name]) for ns, t in tables.items()
               if ns != builtin_ns and ident.name in t]
    if not matches:
        raise IdentifierError(f"未找到: {ident.name}")
    if len(matches) == 1:
        return matches[0][1]

    nss = ", ".join(sorted(ns for ns, _ in matches))
    raise IdentifierError(
        f"{ident.name!r} 在多个命名空间中定义（{nss}）；"
        f"请使用 ns:name 形式"
    )


# --------------------------------------------------------------------------- #
# 名字匹配（通配）
# --------------------------------------------------------------------------- #

def _split_name(name: str) -> tuple[str, str]:
    ns, sep, bare = name.partition(":")
    return (ns, bare) if sep else ("", name)


def _ns(name: str) -> str:
    return _split_name(name)[0]


def _bare(name: str) -> str:
    return _split_name(name)[1]


def _resolve_bare(bare: str, names: list[str]) -> list[str] | None:
    """裸名唯一匹配（内置优先）；多义 → ``None``。"""
    hits = [n for n in names if _bare(n) == bare]
    if not hits:
        return []
    builtin = [n for n in hits if _ns(n) in ("", BUILTIN_NAMESPACE)]
    if len(builtin) == 1:
        return builtin
    if len(hits) == 1:
        return hits
    return None


def match_names(patterns: Iterable[str] | None,
                names: Iterable[str]) -> tuple[list[str], Optional[str]]:
    """按五形态匹配 ``ns:name`` 目标名（category / NAME / module / tag 通用）。

    形态：``*`` 全部 / ``ns:*`` 该命名空间 / ``*:bare`` 跨空间同名（可多命中）/
    ``ns:bare`` 精确 / 裸名唯一（内置优先）。``patterns`` 为 ``None`` 表示不限。

    返回 ``(命中, 未命中原因)``；**不抛异常** —— 调用方据此决定告警还是报错
    （覆盖表靠这一点实现「写错目标名只告警」）。
    """
    pool = list(names)
    if patterns is None:
        return pool, None

    hits: list[str] = []
    reasons: list[str] = []

    def _take(items: Iterable[str]) -> None:
        for n in items:
            if n not in hits:
                hits.append(n)

    for pat in patterns:
        p = pat.strip()
        if p == "*":
            _take(pool)
            continue
        if p.startswith("*:") and p.count(":") == 1:
            found = [n for n in pool if _bare(n) == p[2:]]
        elif p.endswith(":*") and p.count(":") == 1:
            found = [n for n in pool if _ns(n) == p[:-2]]
        elif ":" in p:
            ns, _, bare = p.partition(":")
            found = [n for n in pool if _split_name(n) == (ns, bare)]
        else:
            found = _resolve_bare(p, pool)
            if found is None:
                cand = ", ".join(n for n in pool if _bare(n) == p)
                reasons.append(f"裸名 {p!r} 命中多个（{cand}）：请改用 ns:bare")
                continue
        if not found:
            reasons.append(f"未找到 {p!r}")
            continue
        _take(found)
    return hits, ("；".join(reasons) or None)


def same_identifier(a: str, b: str, *,
                    default_namespace: str = BUILTIN_NAMESPACE) -> bool:
    """两个名字是否指向同一标识（``ns:bare`` 与裸名等价）。

    专供"同一个名字在两处写"的比较（``-f FORMAT`` 与 ``--override NAME$…``、
    pipeline 里的模块引用与模块自身的 ``qualified_name``），避免
    ``builtin:docx`` 与 ``docx`` 被当成两个东西。非法形态按字面比较。
    """
    try:
        return (Identifier.parse(str(a), default_namespace=default_namespace)
                == Identifier.parse(str(b),
                                    default_namespace=default_namespace))
    except ValueError:
        return str(a) == str(b)


__all__ = [
    "Identifier", "IdentifierError", "resolve", "same_identifier",
    "match_names", "BUILTIN_NAMESPACE",
]