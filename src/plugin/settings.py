# -*- coding: utf-8 -*-
"""插件配置：``data/plugins/<ns>.json`` 的读写。

- 每插件一份独立文件（顶层为对象，键值自定）；
- ``load_settings`` 带 mtime 缓存、返回**副本**（改返回值不影响缓存）；
- ``save_settings`` 原子写（``core.config.write_json_atomic``）；
- 插件侧只读：``ctx.settings``（见 ``module.context``）。

与「覆盖表」的分工：覆盖表改的是 **pipeline 内容**（模块参数）；
插件配置放插件的自定设置（如站点域名、并发），由插件自己读。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from ..core.config import ConfigError, read_text_smart, write_json_atomic
from ..core.console import get_logger

_log = get_logger("plugin.settings")

_DIRNAME = "plugins"
_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}


def settings_path(data_dir: Path | str, ns: str) -> Path:
    """插件 ``ns`` 的配置文件路径（``<data_dir>/plugins/<ns>.json``）。"""
    name = str(ns or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        raise ValueError(f"插件命名空间不合法：{ns!r}")
    return Path(data_dir) / _DIRNAME / f"{name}.json"


def load_settings(data_dir: Path | str, ns: str) -> dict[str, Any]:
    """读插件配置；文件不存在 → 空 dict；语法错 → ``ConfigError``。

    返回**副本**：调用方（插件）改了不会污染缓存，也不会写回磁盘。
    """
    path = settings_path(data_dir, ns)
    try:
        st = path.stat()
    except OSError:
        return {}

    key = (str(path), st.st_mtime_ns, st.st_size)
    cached = _CACHE.get(key)
    if cached is not None:
        return copy.deepcopy(cached)

    try:
        text = read_text_smart(path.name, path.read_bytes())
    except (OSError, ValueError) as e:
        raise ConfigError(f"插件配置读取失败：{e}", path=path) from e
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"插件配置不是合法 JSON：{e.msg}"
            f"（第 {e.lineno} 行第 {e.colno} 列）", path=path) from e
    if not isinstance(raw, dict):
        raise ConfigError(
            f"插件配置顶层必须是对象，实际是 {type(raw).__name__}", path=path)

    _CACHE.clear()
    _CACHE[key] = raw
    return copy.deepcopy(raw)


def save_settings(data_dir: Path | str, ns: str,
                  data: dict[str, Any]) -> Path:
    """原子写插件配置；返回写入路径。"""
    if not isinstance(data, dict):
        raise ValueError("插件配置必须是对象")
    path = settings_path(data_dir, ns)
    write_json_atomic(path, data)
    _CACHE.clear()
    return path


__all__ = ["settings_path", "load_settings", "save_settings"]
