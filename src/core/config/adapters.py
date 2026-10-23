# -*- coding: utf-8 -*-
"""配置值适配：原始 JSON / CLI 字符串 → Python 值。"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from .fields import Field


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


def _coerce(f: Field, raw: Any, root: Path) -> Any:
    if f.type == "path":
        return _to_path(raw, root, f.relative)
    if f.type == "path_optional":
        s = str(raw or "").strip()
        if not s:
            return None
        return _to_path(raw, root, f.relative)
    if f.type == "path_list":
        return _to_path_list(raw, root, f.relative)
    if f.type == "json":
        return _to_json(raw)
    if f.type == "int":
        try:
            return int(raw)
        except (TypeError, ValueError) as e:
            raise ValueError(f"需要整数，得到 {raw!r}") from e
    if f.type == "float":
        try:
            return float(raw)
        except (TypeError, ValueError) as e:
            raise ValueError(f"需要数字，得到 {raw!r}") from e
    if f.type == "bool":
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "on")
    return str(raw) if raw is not None else ""


__all__ = ["_coerce", "_to_json", "_to_path", "_to_path_list"]
