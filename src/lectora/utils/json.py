# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""JSON 文件读写与通用文本解码。"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Optional

from ..typecheck import FreeDict
from .errors import ConfigError


def read_json(path: str | Path) -> FreeDict:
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


def deep_merge(base: FreeDict, patch: FreeDict) -> FreeDict:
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


__all__ = [
    "read_json", "write_json_atomic", "deep_merge", "read_text_smart",
]
