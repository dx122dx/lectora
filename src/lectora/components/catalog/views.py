# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""配置层数据源与导出格式：加载、惰性缓存、单一错误语义。

只依赖 ``AppConfig`` 与插件注册表；不建 VFS / Library、不取身份。只读命令
（``sources list`` / ``info`` / ``export --list``）与运行期环境因此共用同一条
加载路径 —— 缓存与错误口径只有一份，命令层不再自己调 ``collect_sources``。

:class:`SourceCatalog` / :class:`FormatCatalog` 是实际对象，
``session.get[SourcesComponent]()`` / ``session.get[FormatsComponent]()`` 分别持有它们的实例。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from lectora.components.config.app import AppConfig
from lectora.components.config.errors import ConfigError
from .sources import (FormatItem, SourceInfo, collect_formats, collect_sources,
                    find_format)
from lectora.utils.identifier import Identifier
from lectora.utils.registry_domain import RegistryDomain

if TYPE_CHECKING:  # 仅类型：运行期不依赖贡献域实现
    from lectora.components.contribution.registry import Contributions


class SourceCatalog:
    """数据源的惰性加载与缓存（本地在前、贡献记录在后）。"""

    def __init__(self, config: AppConfig,
                 contributions: Optional["Contributions"] = None) -> None:
        self.config: AppConfig = config
        self.contributions: Optional["Contributions"] = contributions
        self._sources: list[SourceInfo] = []
        self._error: Optional[ConfigError] = None
        self._tags: Optional[RegistryDomain[Identifier]] = None
        self._loaded: bool = False

    def sources(self) -> list[SourceInfo]:
        """已配置的数据源；加载失败时返回空表，原因见 :meth:`error`。"""
        if not self._loaded:
            try:
                self._sources = collect_sources(
                    self.config.snapshot.sources, self.contributions)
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

    def require(self) -> list[SourceInfo]:
        """同 :meth:`sources`，但有配置错误时直接抛出。"""
        err = self.error()
        if err is not None:
            raise err
        return self.sources()

    def tags(self) -> RegistryDomain[Identifier]:
        """``tag → 源 id`` 的反向索引（多值域），与 sources 同缓存、同失效。"""
        if self._tags is None:
            domain: RegistryDomain[Identifier] = RegistryDomain(
                "tag", multi=True)
            for source in self.sources():
                for tag in source.tags:
                    domain.register(tag, source.identifier)
            self._tags = domain
        return self._tags

    def reset(self) -> None:
        """丢弃缓存，下次访问重新读文件。"""
        self._sources = []
        self._error = None
        self._tags = None
        self._loaded: bool = False


class FormatCatalog:
    """导出格式的惰性加载与缓存（本地在前、插件在后）。"""

    def __init__(self, config: AppConfig,
                 contributions: Optional["Contributions"] = None) -> None:
        self.config: AppConfig = config
        self.contributions: Optional["Contributions"] = contributions
        self._formats: Optional[list[FormatItem]] = None
        self._error: Optional[ConfigError] = None

    def formats(self) -> list[FormatItem]:
        """导出格式；配置有误时返回空表，原因见 :meth:`error`。"""
        if self._formats is None:
            try:
                base = collect_formats(
                    self.config.snapshot.export_config, self.contributions)
                self._error = None
            except ConfigError as e:
                self._error = e
                base = []
            self._formats = base
        return self._formats

    def error(self) -> Optional[ConfigError]:
        """本次加载的配置错误（``None`` = 正常）。"""
        self.formats()
        return self._error

    def require(self) -> list[FormatItem]:
        """同 :meth:`formats`，但有配置错误时直接抛出。"""
        err = self.error()
        if err is not None:
            raise err
        return self.formats()

    def find(self, name: str) -> Optional[FormatItem]:
        """按 ``ns:bare`` 查找（裸名按内置命名空间补齐）。"""
        return find_format(self.require(), name)

    def reset(self) -> None:
        """丢弃缓存，下次访问重新读文件。"""
        self._formats = None
        self._error = None


__all__ = ["SourceCatalog", "FormatCatalog"]
