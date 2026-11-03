# -*- coding: utf-8 -*-
"""配置文档解析：JSON 数组契约（sources / exports）。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Optional

from lectora.utils.errors import ConfigError
from lectora.utils.json import read_text_smart


def parse_json_list(name: str, text: str, *, kind: str,
                    path: Optional[Path] = None,
                    schema: Any = None) -> list[dict[str, Any]]:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"{name} 不是合法的 JSON：{e.msg}"
            f"（第 {e.lineno} 行第 {e.colno} 列）",
            path=path,
        ) from e

    if not isinstance(raw, list):
        raise ConfigError(
            f"{name} 顶层必须是数组，实际是 {type(raw).__name__}", path=path)

    from lectora.typecheck import check_meta

    for i, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ConfigError(
                f"{name} 第 {i} 项必须是对象，实际是 {type(item).__name__}",
                path=path,
            )
        if schema is not None:
            check_meta(item, schema, where=f"{name}#{i}")
        item_id = item.get("id")
        if not item_id:
            raise ConfigError(
                f"{name} 第 {i} 项缺少 id 字段"
                f"（旧字段 name 不再作标识：把 \"name\" 改成 \"id\"；"
                f"人读名另写在 \"name\"，可省）", path=path)
        if kind == "导出格式":
            pipeline = item.get("pipeline")
            if pipeline is not None and not isinstance(pipeline, list):
                raise ConfigError(
                    f"{name} 第 {i} 项（{item_id}）pipeline 必须是数组",
                    path=path)
    return raw


def _load_json_list(p: Path, *, kind: str,
                    schema: Any = None) -> list[dict[str, Any]]:
    try:
        data = p.read_bytes()
    except OSError as e:
        raise ConfigError(f"无法读取 {p}: {e}", path=p) from e
    try:
        text = read_text_smart(p.name, data)
    except ValueError as e:
        raise ConfigError(f"{p.name} 无法解码为文本：{e}", path=p) from e
    return parse_json_list(p.name, text, kind=kind, path=p, schema=schema)


def _as_path_list(files: str | Path | Iterable[str | Path]) -> list[Path]:
    if isinstance(files, (str, Path)):
        return [Path(files)]
    return [Path(f) for f in files]


__all__ = ["parse_json_list"]
