# -*- coding: utf-8 -*-
"""配置值适配：原始 JSON / CLI 字符串 → Python 值。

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


class ConfigType(Protocol):
    """字段类型适配器。

    ``label`` 是帮助表 / 文档里的类型名（与旧字符串 type 完全一致）；
    ``adapt`` 把原始值转成该字段的 Python 值，非法输入抛 ``ValueError``。
    """

    label: str

    def adapt(self, raw: Any, *, root: Path) -> Any: ...


def _to_path(raw: Any, root: Path, relative: bool) -> Path:
    if isinstance(raw, Path):
        p = raw
    else:
        s = str(raw or "").strip()
        if not s:
            raise ValueError("路径不能为空")
        p = Path(s)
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
        raise ValueError(
            f"path_list 需要字符串或列表，得到 {type(raw).__name__}")

    out: list[Path] = []
    for item in items:
        s = str(item or "").strip()
        if s:
            out.append(_to_path(s, root, relative))
    return out


def _to_json(raw: Any) -> Any:
    """json 类型字段：dict / list 深拷贝；字符串按 JSON 解析（兼容 -c 覆盖）。"""
    if isinstance(raw, (dict, list)):
        return copy.deepcopy(raw)
    s = str(raw or "").strip()
    if not s:
        return {}
    try:
        return json.loads(s)
    except json.JSONDecodeError as e:
        raise ValueError(f"需要 JSON 文本：{e.msg}") from e


class StrType:
    label = "str"

    def adapt(self, raw: Any, *, root: Path) -> str:
        return str(raw) if raw is not None else ""


class IntType:
    label = "int"

    def adapt(self, raw: Any, *, root: Path) -> int:
        try:
            return int(raw)
        except (TypeError, ValueError) as e:
            raise ValueError(f"需要整数，得到 {raw!r}") from e


class FloatType:
    label = "float"

    def adapt(self, raw: Any, *, root: Path) -> float:
        try:
            return float(raw)
        except (TypeError, ValueError) as e:
            raise ValueError(f"需要数字，得到 {raw!r}") from e


class BoolType:
    label = "bool"

    def adapt(self, raw: Any, *, root: Path) -> bool:
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "on")


class JsonType:
    label = "json"

    def adapt(self, raw: Any, *, root: Path) -> Any:
        return _to_json(raw)


@dataclass(frozen=True)
class PathType:
    """路径字段：相对路径按 ``root`` 解析；``optional`` 时空串 → ``None``。"""

    relative: bool = True
    optional: bool = False

    @property
    def label(self) -> str:
        return "path_optional" if self.optional else "path"

    def adapt(self, raw: Any, *, root: Path) -> Path | None:
        if self.optional:
            s = str(raw or "").strip()
            if not s:
                return None
        return _to_path(raw, root, self.relative)


@dataclass(frozen=True)
class PathListType:
    """路径列表字段：字符串按 ``os.pathsep`` 拆分。"""

    relative: bool = True
    label: str = "path_list"

    def adapt(self, raw: Any, *, root: Path) -> list[Path]:
        return _to_path_list(raw, root, self.relative)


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
    "_to_json", "_to_path", "_to_path_list",
]
