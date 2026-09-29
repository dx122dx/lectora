# -*- coding: utf-8 -*-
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

保留字（RESERVED_CHARS）：
    identifier（ns / name 各自）不允许出现下列字符；``:`` 只允许作为
    ns / name 的**一个**分隔符出现。写 ``--override`` 或 URL 片段时都
    依赖这些保留字做切分。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, TypeVar

T = TypeVar("T")

BUILTIN_NAMESPACE = "builtin"

# identifier 内部禁止出现的字符（':' 由 parse 单独处理，不在此表内）
RESERVED_CHARS = frozenset(
    "!$@,=;#+`'\"\\|&<>()[]{}*?~^%"
)


def _check_reserved(s: str, what: str) -> None:
    bad = sorted(set(s) & RESERVED_CHARS)
    if bad:
        raise ValueError(
            f"{what} 含保留字符 {bad}：{s!r}")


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
        - ``ns`` / ``name`` 含保留字 → ``ValueError``；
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
            _check_reserved(ns, "namespace")
            _check_reserved(name, "name")
            return cls(ns, name)

        _check_reserved(s, "name")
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
    "BUILTIN_NAMESPACE", "RESERVED_CHARS",
]