# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""配置值适配：原始 JSON / CLI 文本 → Python 值。

两条输入通道分开：

- ``adapt(raw, *, root)``：**JSON 形态**（配置文件里的值 / 已解析的 Python 值）。
  严格——类型不对就抛 :class:`AdaptFallback`，不静默强转。
- ``from_cli(text)``：**命令行文本**（``-c`` / ``-D``）。宽容解析只留在这里
  （``"true"`` / ``"YES"`` / ``"on"``），因为命令行里本来只有字符串。

适配器只负责**类型转换**；取值合法性（非负、上下界、归一）由
``Field.validator`` 负责，两者不混。
"""
from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .errors import AdaptFallback


class ValueType(Protocol):
    """字段类型适配器。

    ``label`` 是帮助表 / 文档里的类型名；``py_type`` 是存根里用的 Python
    注解文本；``adapt`` 把 JSON 形态的原始值转成该字段的 Python 值，非法输入
    抛 :class:`AdaptFallback`；``from_cli`` 把命令行文本转成 ``adapt`` 能接受
    的形态。

    ``label`` / ``py_type`` 声明为**只读**成员：实现侧两种写法都有 ——
    frozen dataclass 字段（``IntType.label``）与 property（``OptionalType``），
    两者都不可写；协议若声明成可变成员，实现侧就一律判为不兼容。
    """

    @property
    def label(self) -> str: ...
    @property
    def py_type(self) -> str: ...

    def adapt(self, raw: Any, *, root: Path) -> Any: ...
    def from_cli(self, text: str) -> Any: ...


def _to_path(raw: Any, root: Path, relative: bool) -> Path:
    if isinstance(raw, Path):
        p = raw
    elif isinstance(raw, str):
        s = raw.strip()
        if not s:
            raise AdaptFallback("路径不能为空")
        p = Path(s)
    else:
        raise AdaptFallback(f"需要路径字符串，得到 {type(raw).__name__}")
    if not p.is_absolute() and relative:
        p = root / p
    return p.expanduser().resolve()


def _to_path_list(raw: Any, root: Path, relative: bool) -> list[Path]:
    if isinstance(raw, Path):
        items: list[Any] = [raw]
    elif isinstance(raw, str):
        items = raw.split(os.pathsep)
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise AdaptFallback(
            f"需要路径列表或字符串，得到 {type(raw).__name__}")

    out: list[Path] = []
    for item in items:
        if not isinstance(item, str):
            raise AdaptFallback(
                f"需要路径字符串，得到 {type(item).__name__}")
        s = item.strip()
        if s:
            out.append(_to_path(s, root, relative))
    return out


class StrType:
    label = "str"
    py_type = "str"

    def adapt(self, raw: Any, *, root: Path) -> str:
        if not isinstance(raw, str):
            raise AdaptFallback(f"需要字符串，得到 {type(raw).__name__}")
        return raw

    def from_cli(self, text: str) -> str:
        return text


@dataclass(frozen=True)
class IntType:
    """整数适配器。

    ``min`` / ``max`` 是闭区间；``strict=False`` 时越界值钳到边界
    （用于「负数没有意义、归一成 0 即可」的字段）。
    """

    min: int | None = None
    max: int | None = None
    strict: bool = True
    label: str = "int"
    py_type = "int"

    def adapt(self, raw: Any, *, root: Path) -> int:
        # bool 是 int 的子类，单独挡掉
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise AdaptFallback(f"需要整数，得到 {type(raw).__name__}")
        return _check_bounds(raw, self.min, self.max, self.strict)

    def from_cli(self, text: str) -> int:
        try:
            return int(text)
        except (TypeError, ValueError):
            raise AdaptFallback(f"需要整数，得到 {text!r}") from None


@dataclass(frozen=True)
class FloatType:
    """浮点适配器；``min`` / ``max`` / ``strict`` 语义同 :class:`IntType`。"""

    min: float | None = None
    max: float | None = None
    strict: bool = True
    label: str = "float"
    py_type = "float"

    def adapt(self, raw: Any, *, root: Path) -> float:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise AdaptFallback(f"需要数字，得到 {type(raw).__name__}")
        return _check_bounds(float(raw), self.min, self.max, self.strict)

    def from_cli(self, text: str) -> float:
        try:
            return float(text)
        except (TypeError, ValueError):
            raise AdaptFallback(f"需要数字，得到 {text!r}") from None


def _check_bounds(value: Any, lo: Any, hi: Any, strict: bool) -> Any:
    """闭区间检查；``strict=False`` 时越界钳到边界而不是报错。"""
    if lo is not None and value < lo:
        if strict:
            raise AdaptFallback(f"不能小于 {lo}", value=lo)
        return lo
    if hi is not None and value > hi:
        if strict:
            raise AdaptFallback(f"不能大于 {hi}", value=hi)
        return hi
    return value


_TRUE_WORDS = ("1", "true", "yes", "on")
_FALSE_WORDS = ("0", "false", "no", "off")


def to_bool(raw: Any) -> bool:
    """宽松布尔解析的唯一实现（URL 查询参数等「给了就算真」的场景）。

    不认的词一律 False：调用方拿到的都是外部文本，严格化会让既有请求失效。
    需要「非法即报错」的场合（命令行引导键）用 ``BoolType(strict=True)``。
    """
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in _TRUE_WORDS


@dataclass(frozen=True)
class BoolType:
    """布尔适配器。

    ``strict=True`` 时命令行文本必须落在真/假词表里，其余抛
    :class:`AdaptFallback`；默认宽松（不认识的一律 False）。
    """

    strict: bool = False
    label: str = "bool"
    py_type = "bool"

    def adapt(self, raw: Any, *, root: Path) -> bool:
        if not isinstance(raw, bool):
            raise AdaptFallback(f"需要布尔值，得到 {type(raw).__name__}")
        return raw

    def from_cli(self, text: str) -> bool:
        if not self.strict:
            return to_bool(text)
        s = str(text if text is not None else "").strip().lower()
        if s in _TRUE_WORDS:
            return True
        if s in _FALSE_WORDS:
            return False
        raise AdaptFallback(f"需要布尔值，得到 {text!r}")


class JsonType:
    label = "json"
    py_type = "dict[str, Any]"

    def adapt(self, raw: Any, *, root: Path) -> Any:
        if not isinstance(raw, (dict, list)):
            raise AdaptFallback(
                f"需要 JSON 对象或数组，得到 {type(raw).__name__}")
        return copy.deepcopy(raw)

    def from_cli(self, text: str) -> Any:
        s = str(text or "").strip()
        if not s:
            return {}
        try:
            return json.loads(s)
        except json.JSONDecodeError as e:
            raise AdaptFallback(f"需要 JSON 文本：{e.msg}") from None


@dataclass(frozen=True)
class PathType:
    """路径字段：相对路径按 ``root`` 解析。"""

    relative: bool = True
    label: str = "path"
    py_type = "Path"

    def adapt(self, raw: Any, *, root: Path) -> Path:
        return _to_path(raw, root, self.relative)

    def from_cli(self, text: str) -> str:
        return text


@dataclass(frozen=True)
class PathListType:
    """路径列表字段：字符串按 ``os.pathsep`` 拆分。"""

    relative: bool = True
    label: str = "path_list"
    py_type = "list[Path]"

    def adapt(self, raw: Any, *, root: Path) -> list[Path]:
        return _to_path_list(raw, root, self.relative)

    def from_cli(self, text: str) -> str:
        return text


@dataclass(frozen=True)
class OptionalType:
    """可选值：``None`` / 空文本 = 未给，其余交给内层适配器。

    ``validator`` 由装配层跳过 ``None``，因此可选字段的缺席不算非法值。
    """

    inner: ValueType
    label: str
    py_type: str = ""

    def __post_init__(self) -> None:
        if not self.py_type:
            object.__setattr__(self, "py_type",
                               f"Optional[{self.inner.py_type}]")

    def adapt(self, raw: Any, *, root: Path) -> Any:
        if raw is None:
            return None
        if isinstance(raw, str) and not raw.strip():
            return None
        return self.inner.adapt(raw, root=root)

    def from_cli(self, text: str) -> Any:
        if not str(text if text is not None else "").strip():
            return None
        return self.inner.from_cli(text)


STR = StrType()
INT = IntType()
FLOAT = FloatType()
BOOL = BoolType()
BOOL_STRICT = BoolType(strict=True)
BOOL_OPT = OptionalType(BOOL_STRICT, "bool_optional")
JSON = JsonType()
PATH = PathType()
PATH_OPT = OptionalType(PATH, "path_optional")
PATH_LIST = PathListType()
STR_OPT = OptionalType(STR, "str_optional")

__all__ = [
    "ValueType",
    "StrType", "IntType", "FloatType", "BoolType", "JsonType",
    "PathType", "PathListType", "OptionalType",
    "STR", "INT", "FLOAT", "BOOL", "BOOL_STRICT", "BOOL_OPT", "JSON",
    "PATH", "PATH_OPT", "PATH_LIST", "STR_OPT",
    "to_bool",
    "_to_path", "_to_path_list",
]
