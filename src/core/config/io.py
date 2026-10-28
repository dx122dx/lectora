# -*- coding: utf-8 -*-
"""JSON 文件读写与通用解码。"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable, Optional

from .errors import ConfigError


def read_json(path: str | Path) -> dict:
    """读取 JSON 文件为 dict。

    - 空文件 → ``{}``（宽容；用户可能刚创建了空文件）
    - 顶层非 dict / 非法 JSON / 无法解码 / 读失败 → ``ConfigError``
    - BOM 兼容（utf-8-sig）；非 UTF-8 尝试 gb18030
    """
    p = Path(path)

    try:
        data = p.read_bytes()
    except OSError as e:
        raise ConfigError(f"无法读取 {p}: {e}", path=p) from e

    if not data:
        return {}

    text: Optional[str] = None
    last_err: Optional[Exception] = None
    for enc in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            text = data.decode(enc)
            break
        except (UnicodeDecodeError, LookupError) as e:
            last_err = e
    if text is None:
        raise ConfigError(
            f"{p.name} 无法解码为文本"
            f"（尝试过 utf-8-sig / gb18030 / utf-16）：{last_err}",
            path=p,
        )

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"{p.name} 不是合法的 JSON：{e.msg}"
            f"（第 {e.lineno} 行第 {e.colno} 列）",
            path=p,
        ) from e

    if not isinstance(raw, dict):
        raise ConfigError(
            f"{p.name} 顶层必须是对象，实际是 {type(raw).__name__}",
            path=p,
        )
    return raw


def write_json_atomic(path: str | Path, data: Any) -> None:
    """原子写 JSON 文件。

    步骤：同目录创建 ``.tmp`` → 写入 → ``os.replace`` 到目标。
    失败时清理临时文件。同目录保证同盘（Windows ``os.replace`` 需同盘）。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    tmp_path: Optional[str] = None
    try:
        fd, tmp = tempfile.mkstemp(
            prefix=p.name + ".",
            suffix=".tmp",
            dir=str(p.parent),
        )
        tmp_path = tmp
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, p)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def deep_merge(base: dict, patch: dict) -> dict:
    """递归合并两个 dict。

    - dict + dict → 递归合并
    - 其它情况   → patch 覆盖 base
    - 不修改 base / patch
    """
    out = dict(base)
    for k, v in patch.items():
        cur = out.get(k)
        if isinstance(cur, dict) and isinstance(v, dict):
            out[k] = deep_merge(cur, v)
        else:
            out[k] = v
    return out


# =========================================================================== #
# 通用解码 / 解析
# =========================================================================== #

_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


def read_text_smart(name: str, data: bytes) -> str:
    """把字节流解码为文本。"""
    if not data:
        return ""
    order = ("utf-16",) if data[:2] in _UTF16_BOMS else (
        "utf-8-sig", "gb18030", "utf-16")
    last_err: Optional[Exception] = None
    for enc in order:
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError) as e:
            last_err = e
    raise ValueError(
        f"{name} 无法解码为文本（尝试过 {' / '.join(order)}）：{last_err}"
    )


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

    from ...typecheck import check_meta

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


__all__ = [
    "read_json", "write_json_atomic", "deep_merge", "read_text_smart",
    "parse_json_list",
]
