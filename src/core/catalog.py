# -*- coding: utf-8 -*-
"""配置层目录：数据源 / 导出格式 / 标签的惰性缓存与错误口径。

只依赖 ``AppConfig`` 与插件注册表；不建 VFS / Library、不取身份。因此
``sources list`` / ``export --list`` 这类只读命令与运行期环境共用**同一份**
缓存：命令层不再自己造一个 catalog（那会让「看到的数据源」有两个快照）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from .config import (AppConfig, ConfigError, FormatItem, SourceInfo,
                     collect_formats, find_format)
from .identifier import Identifier
from .registry_domain import RegistryDomain
from .source_catalog import SourceCatalog

if TYPE_CHECKING:  # 仅类型：core 运行期不依赖 plugin
    from ..plugin.registry import PluginRegistry


class Catalog:
    """数据源 + 导出格式的惰性视图（本地在前、插件在后）。"""

    def __init__(self, config: AppConfig,
                 registry: Optional["PluginRegistry"] = None) -> None:
        self.config = config
        self.registry = registry
        self._sources = SourceCatalog(config, registry)
        self._formats: Optional[list[FormatItem]] = None
        self._formats_error: Optional[ConfigError] = None

    # ------------------------------------------------------------------ #
    # sources
    # ------------------------------------------------------------------ #

    def sources(self) -> list[SourceInfo]:
        """已配置的数据源；加载失败时返回空表，原因见 :meth:`sources_error`。"""
        return self._sources.sources()

    def sources_error(self) -> Optional[ConfigError]:
        return self._sources.error()

    def require_sources(self) -> list[SourceInfo]:
        err = self.sources_error()
        if err is not None:
            raise err
        return self.sources()

    def tags(self) -> "RegistryDomain[Identifier]":
        """标签域（tag → 源 id），与 sources 同缓存、同失效。"""
        return self._sources.tags()

    # ------------------------------------------------------------------ #
    # formats
    # ------------------------------------------------------------------ #

    def formats(self) -> list[FormatItem]:
        """导出格式；配置有误时返回空表，原因见 :meth:`formats_error`。"""
        if self._formats is None:
            try:
                base = collect_formats(self.config.snapshot.export_config,
                                      self.registry)
                self._formats_error = None
            except ConfigError as e:
                self._formats_error = e
                base = []
            self._formats = base
        return self._formats

    def formats_error(self) -> Optional[ConfigError]:
        self.formats()
        return self._formats_error

    def require_formats(self) -> list[FormatItem]:
        err = self.formats_error()
        if err is not None:
            raise err
        return self.formats()

    def find_format(self, name: str) -> Optional[FormatItem]:
        return find_format(self.require_formats(), name)

    # ------------------------------------------------------------------ #
    # 重载
    # ------------------------------------------------------------------ #

    def reload(self) -> None:
        """丢弃缓存（下次访问重新读文件）。"""
        self._sources.reset()
        self._formats = None
        self._formats_error = None


__all__ = ["Catalog"]
