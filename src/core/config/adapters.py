# -*- coding: utf-8 -*-
"""配置值适配：原始 JSON / CLI 文本 → Python 值。

两条输入通道分开：

- ``adapt(raw, *, root)``：**JSON 形态**（配置文件里的值）。严格——类型不对
  就抛 :class:`~src.core.config.errors.ConfigAdaptFallback`，不静默强转
  （``"content": 123`` 以前会被 ``str()`` 吞成路径 ``123``）。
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

from .errors import ConfigAdaptFallback


class ConfigType(Protocol):
    """字段类型适配器。

    ``label`` 是帮助表 / 文档里的类型名（与旧字符串 type 完全一致）；
    ``py_type`` 是存根里用的 Python 注解文本；``adapt`` 把 JSON 形态的原始值
    转成该字段的 Python 值，非法输入抛
    :class:`~src.core.config.errors.ConfigAdaptFallback`；``from_cli`` 把命令行
    文本转成 ``adapt`` 能接受的形态。

    ``label`` / ``py_type`` 声明为**只读**成员：实现侧两种写法都有 ——
    frozen dataclass 字段（``IntType.label``）与 property（``PathType.label``），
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
            raise ConfigAdaptFallback("路径不能为空")
        p = Path(s)
    else:
        raise ConfigAdaptFallback(f"需要路径字符串，得到 {type(raw).__name__}")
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
        raise ConfigAdaptFallback(
            f"需要路径列表或字符串，得到 {type(raw).__name__}")

    out: list[Path] = []
    for item in items:
        if not isinstance(item, str):
            raise ConfigAdaptFallback(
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
            raise ConfigAdaptFallback(f"需要字符串，得到 {type(raw).__name__}")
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
            raise ConfigAdaptFallback(f"需要整数，得到 {type(raw).__name__}")
        return _check_bounds(raw, self.min, self.max, self.strict)

    def from_cli(self, text: str) -> int:
        try:
            return int(text)
        except (TypeError, ValueError):
            raise ConfigAdaptFallback(f"需要整数，得到 {text!r}") from None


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
            raise ConfigAdaptFallback(f"需要数字，得到 {type(raw).__name__}")
        return _check_bounds(float(raw), self.min, self.max, self.strict)

    def from_cli(self, text: str) -> float:
        try:
            return float(text)
        except (TypeError, ValueError):
            raise ConfigAdaptFallback(f"需要数字，得到 {text!r}") from None


def _check_bounds(value: Any, lo: Any, hi: Any, strict: bool) -> Any:
    """闭区间检查；``strict=False`` 时越界钳到边界而不是报错。"""
    if lo is not None and value < lo:
        if strict:
            raise ConfigAdaptFallback(f"不能小于 {lo}", value=lo)
        return lo
    if hi is not None and value > hi:
        if strict:
            raise ConfigAdaptFallback(f"不能大于 {hi}", value=hi)
        return hi
    return value


_TRUE_WORDS = ("1", "true", "yes", "on")


def to_bool(raw: Any) -> bool:
    """宽松布尔解析的唯一实现（``BoolType.from_cli`` 与 sources.json 共用）。"""
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in _TRUE_WORDS


class BoolType:
    label = "bool"
    py_type = "bool"

    def adapt(self, raw: Any, *, root: Path) -> bool:
        if not isinstance(raw, bool):
            raise ConfigAdaptFallback(f"需要布尔值，得到 {type(raw).__name__}")
        return raw

    def from_cli(self, text: str) -> bool:
        return to_bool(text)


class JsonType:
    label = "json"
    py_type = "dict[str, Any]"

    def adapt(self, raw: Any, *, root: Path) -> Any:
        if not isinstance(raw, (dict, list)):
            raise ConfigAdaptFallback(
                f"需要 JSON 对象或数组，得到 {type(raw).__name__}")
        return copy.deepcopy(raw)

    def from_cli(self, text: str) -> Any:
        s = str(text or "").strip()
        if not s:
            return {}
        try:
            return json.loads(s)
        except json.JSONDecodeError as e:
            raise ConfigAdaptFallback(f"需要 JSON 文本：{e.msg}") from None


@dataclass(frozen=True)
class PathType:
    """路径字段：相对路径按 ``root`` 解析；``optional`` 时空串 → ``None``。"""

    relative: bool = True
    optional: bool = False

    @property
    def label(self) -> str:
        return "path_optional" if self.optional else "path"

    @property
    def py_type(self) -> str:
        return "Optional[Path]" if self.optional else "Path"

    def adapt(self, raw: Any, *, root: Path) -> Path | None:
        if self.optional and (raw is None
                              or (isinstance(raw, str) and not raw.strip())):
            return None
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


STR = StrType()
INT = IntType()
FLOAT = FloatType()
BOOL = BoolType()
JSON = JsonType()
PATH = PathType()
PATH_OPT = PathType(optional=True)
PATH_LIST = PathListType()


__all__ = [
    "ConfigType",
    "StrType", "IntType", "FloatType", "BoolType", "JsonType",
    "PathType", "PathListType",
    "STR", "INT", "FLOAT", "BOOL", "JSON", "PATH", "PATH_OPT", "PATH_LIST",
    "to_bool",
    "_to_path", "_to_path_list",
]
