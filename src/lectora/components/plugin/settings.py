# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件数据目录：``data/plugins/<ns>/`` 下的配置与贡献声明。

布局（``data`` = 由**主体**管理的、明确的、重要的文件；``assets`` 才是多方管理的
**可重建资源**，判据见 ``components/config/__init__.py`` 的目录表）::

    data/plugins/<ns>/config.json          插件配置（``plugins config`` 读写）
    data/plugins/<ns>/contributions.json   本地贡献声明（见 ``plugin/overlay.py``）

- 一个插件一个独立目录：插件自己的一切可写数据只落在一处，便于备份与整体删除；
- ``PluginSettingsStore.load`` 带 mtime 缓存、返回**副本**（改返回值不影响缓存）；
- ``PluginSettingsStore.save`` 原子写（父目录自动创建）；
- 插件侧只读：``ctx.settings``（见 ``module.context``）。

与「覆盖表」的分工：覆盖表改的是 **pipeline 内容**（模块参数）；
插件配置放插件的自定设置（如站点域名、并发），由插件自己读。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Mapping, Optional

from lectora.components.config import ConfigError
from lectora.typecheck import FreeDict
from lectora.utils.console import get_logger
from lectora.utils.dotkeys import dot_set
from lectora.utils.json import read_text_smart, write_json_atomic

_log = get_logger("plugin.settings")

_DIRNAME = "plugins"
#: 插件配置文件名（位于插件自己的数据目录下）。
CONFIG_NAME = "config.json"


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


class PluginSettingsStore:
    """插件配置读写 + 本次运行的命令行覆盖。

    mtime 缓存与 ``-cplugin:`` 覆盖都是本对象的实例状态：放进模块级 dict 会
    在多次 Session 之间串味，也没法在测试里干净地构造两套环境。
    """

    def __init__(self, data_dir: Path | str, *,
                 overrides: Optional[Mapping[str, FreeDict]] = None
                 ) -> None:
        self._data_dir: Path = Path(data_dir)
        self._cache: dict[tuple[str, int, int], FreeDict] = {}
        self._overrides: dict[str, FreeDict] = {}
        self.set_overrides(overrides)

    # ---- 命令行覆盖 ---- #

    def set_overrides(self,
                      mapping: Optional[Mapping[str, FreeDict]]) -> None:
        """装配命令行临时覆盖（``-cplugin:<ns>:<key>=<v>``）。

        **本次运行生效、不落盘**：优先级 ``-cplugin:`` > ``config.json`` > 默认；
        键支持点分路径（与 ``plugins config`` 的 dot 键同一份实现）。
        """
        self._overrides.clear()
        for ns, kv in (mapping or {}).items():
            if kv:
                self._overrides.setdefault(str(ns), {}).update(kv)

    def overrides(self, ns: str) -> FreeDict:
        """该插件当前的命令行覆盖（副本；测试与诊断用）。"""
        return copy.deepcopy(self._overrides.get(str(ns), {}))

    # ---- 路径 ---- #

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    @property
    def root(self) -> Path:
        """``<data_dir>/plugins/``：所有插件数据目录的父目录。"""
        return plugins_root(self._data_dir)

    def settings_path(self, ns: str) -> Path:
        return settings_path(self._data_dir, ns)

    # ---- 读写 ---- #

    def load(self, ns: str, *, with_overrides: bool = True) -> FreeDict:
        """读插件配置；文件不存在 → 空 dict；语法错 → ``ConfigError``。

        返回**副本**：调用方（插件）改了不会污染缓存，也不会写回磁盘。

        ``with_overrides``：是否叠加 ``-cplugin:<ns>:<key>=<v>`` 的**本次运行**
        覆盖。插件侧（``ctx.settings``）用默认值；``plugins config`` 的读写走
        ``False`` —— 否则一次临时覆盖会被固化进盘。
        """
        data = self._load_file(ns)
        if with_overrides:
            for key, value in self._overrides.get(str(ns), {}).items():
                dot_set(data, key, copy.deepcopy(value))
        return data

    def save(self, ns: str, data: FreeDict) -> Path:
        """原子写插件配置（父目录自动创建）；返回写入路径。"""
        if not isinstance(data, dict):
            raise ValueError("插件配置必须是对象")
        path = settings_path(self._data_dir, ns)
        write_json_atomic(path, data)
        self._cache.clear()
        return path

    # ---- 内部 ---- #

    def _load_file(self, ns: str) -> FreeDict:
        """文件本身（mtime 缓存 + 副本）—— 覆盖层绝不进缓存。"""
        path = settings_path(self._data_dir, ns)
        self._migrate_legacy(ns, path)
        try:
            st = path.stat()
        except OSError:
            return {}

        key = (str(path), st.st_mtime_ns, st.st_size)
        cached = self._cache.get(key)
        if cached is None:
            cached = self._read_file(path)
            self._cache.clear()
            self._cache[key] = cached
        return copy.deepcopy(cached)

    @staticmethod
    def _read_file(path: Path) -> FreeDict:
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
        return raw

    def _migrate_legacy(self, ns: str, path: Path) -> None:
        """旧布局 ``plugins/<ns>.json`` → ``plugins/<ns>/config.json``（一次性）。

        为什么要有这一步：布局从「一插件一文件」改成「一插件一目录」后，旧文件不再
        出现在任何读取路径里 —— 直接忽略等于**静默丢配置**（用户会以为设置没生效）。
        搬完即终止：这不是兼容分支，旧路径搬走后不会再被读。

        失败**抛错不吞**：搬不动就明说，不静默退化成空配置。
        """
        old = plugins_root(self._data_dir) / f"{str(ns).strip()}.json"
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


__all__ = ["CONFIG_NAME", "PluginSettingsStore", "plugins_root", "plugin_dir",
           "settings_path"]
