# -*- coding: utf-8 -*-
"""插件数据目录：``data/plugins/<ns>/`` 下的配置与贡献声明。

布局（``data`` = 由**主体**管理的、明确的、重要的文件；``assets`` 才是多方管理的
**可重建资源**，判据见 ``core/config.py`` 的目录表）::

    data/plugins/<ns>/config.json          插件配置（``plugins config`` 读写）
    data/plugins/<ns>/contributions.json   本地贡献声明（见 ``plugin/overlay.py``）

- 一个插件一个独立目录：插件自己的一切可写数据只落在一处，便于备份与整体删除；
- ``load_settings`` 带 mtime 缓存、返回**副本**（改返回值不影响缓存）；
- ``save_settings`` 原子写（``core.config.write_json_atomic``，父目录自动创建）；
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
#: 插件配置文件名（位于插件自己的数据目录下）。
CONFIG_NAME = "config.json"

_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}


def plugins_root(data_dir: Path | str) -> Path:
    """``<data_dir>/plugins/``：各插件数据目录的父目录（枚举插件数据时用）。"""
    return Path(data_dir) / _DIRNAME


def plugin_dir(data_dir: Path | str, ns: str) -> Path:
    """插件数据目录 ``<data_dir>/plugins/<ns>/``。

    **ns 形态的唯一校验点**：配置、贡献声明以及以后的任何插件数据都从这里取路径，
    不在各处重复拼路径、重复判 ``..``。
    """
    name = str(ns or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        raise ValueError(f"插件命名空间不合法：{ns!r}")
    return plugins_root(data_dir) / name


def settings_path(data_dir: Path | str, ns: str) -> Path:
    """插件 ``ns`` 的配置路径（``<data_dir>/plugins/<ns>/config.json``）。"""
    return plugin_dir(data_dir, ns) / CONFIG_NAME


def load_settings(data_dir: Path | str, ns: str) -> dict[str, Any]:
    """读插件配置；文件不存在 → 空 dict；语法错 → ``ConfigError``。

    返回**副本**：调用方（插件）改了不会污染缓存，也不会写回磁盘。
    """
    path = settings_path(data_dir, ns)
    _migrate_legacy(data_dir, ns, path)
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
    """原子写插件配置（父目录自动创建）；返回写入路径。"""
    if not isinstance(data, dict):
        raise ValueError("插件配置必须是对象")
    path = settings_path(data_dir, ns)
    write_json_atomic(path, data)
    _CACHE.clear()
    return path


def _migrate_legacy(data_dir: Path | str, ns: str, path: Path) -> None:
    """旧布局 ``plugins/<ns>.json`` → ``plugins/<ns>/config.json``（一次性）。

    为什么要有这一步：布局从「一插件一文件」改成「一插件一目录」后，旧文件不再出现
    在任何读取路径里 —— 直接忽略等于**静默丢配置**（用户会以为设置没生效）。搬完即
    终止：这不是兼容分支，旧路径搬走后不会再被读。

    失败**抛错不吞**：搬不动就明说，不静默退化成空配置。
    """
    old = plugins_root(data_dir) / f"{str(ns).strip()}.json"
    if path.exists() or not old.is_file():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        old.rename(path)
    except OSError as e:
        raise ConfigError(
            f"插件配置搬迁失败：{old} → {path}（{e}）；"
            f"请手动移动该文件后重试", path=old) from e
    _log.info("插件配置已搬迁到新位置：%s → %s", old, path)


__all__ = ["CONFIG_NAME", "plugins_root", "plugin_dir", "settings_path",
           "load_settings", "save_settings"]
