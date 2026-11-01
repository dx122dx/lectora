# -*- coding: utf-8 -*-
"""配置层数据源加载：本地配置 + 插件贡献，惰性缓存、单一错误语义。

只依赖 ``AppConfig`` 与插件注册表；不建 VFS / Library、不取身份。只读命令
（``sources list`` / ``info``）与运行期环境因此共用同一条加载路径——缓存与
错误口径只有一份，命令层与 ``AppContext`` 都不再自己调 ``collect_sources``。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from .config import AppConfig, ConfigError, SourceInfo, collect_sources

if TYPE_CHECKING:  # 仅类型：core 运行期不依赖 plugin
    from ..plugin.registry import PluginRegistry


class SourceCatalog:
    """数据源的惰性加载与缓存（本地在前、插件在后）。"""

    def __init__(self, config: AppConfig,
                 registry: Optional["PluginRegistry"] = None) -> None:
        self.config = config
        self.registry = registry
        self._sources: list[SourceInfo] = []
        self._error: Optional[ConfigError] = None
        self._loaded = False

    def sources(self) -> list[SourceInfo]:
        """已配置的数据源；加载失败时返回空表，原因见 :meth:`error`。"""
        if not self._loaded:
            try:
                self._sources = collect_sources(
                    self.config.snapshot.sources, self.registry)
                self._error = None
            except ConfigError as e:
                self._sources = []
                self._error = e
            self._loaded = True
        return self._sources

    def error(self) -> Optional[ConfigError]:
        """本次加载的配置错误（``None`` = 正常）。"""
        self.sources()
        return self._error

    def reset(self) -> None:
        """丢弃缓存，下次访问重新读文件。"""
        self._sources = []
        self._error = None
        self._loaded = False


__all__ = ["SourceCatalog"]
