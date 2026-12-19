# -*- coding: utf-8 -*-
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
from lectora.components.config.component import ConfigComponent
from lectora.typecheck import FreeDict
from lectora.components.config.errors import ConfigError
from .sources import (FormatItem, SourceInfo, collect_formats, collect_sources,
                    find_format)
from lectora.core import session as _session
from lectora.core.session import Component
from lectora.utils.identifier import Identifier
from lectora.utils.registry_domain import RegistryDomain

if TYPE_CHECKING:  # 仅类型：运行期不依赖 plugin
    from lectora.core.session import Session
    from lectora.components.plugin.registry import PluginRegistry


class SourceCatalog:
    """数据源的惰性加载与缓存（本地在前、插件在后）。"""

    def __init__(self, config: AppConfig,
                 registry: Optional["PluginRegistry"] = None) -> None:
        self.config: AppConfig = config
        self.registry: Optional["PluginRegistry"] = registry
        self._sources: list[SourceInfo] = []
        self._error: Optional[ConfigError] = None
        self._tags: Optional[RegistryDomain[Identifier]] = None
        self._loaded: bool = False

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
                 registry: Optional["PluginRegistry"] = None) -> None:
        self.config: AppConfig = config
        self.registry: Optional["PluginRegistry"] = registry
        self._formats: Optional[list[FormatItem]] = None
        self._error: Optional[ConfigError] = None

    def formats(self) -> list[FormatItem]:
        """导出格式；配置有误时返回空表，原因见 :meth:`error`。"""
        if self._formats is None:
            try:
                base = collect_formats(
                    self.config.snapshot.export_config, self.registry)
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
        """按 ``ns:bare`` 查找（裸名按 ``builtin`` 补齐）。"""
        return find_format(self.require(), name)

    def reset(self) -> None:
        """丢弃缓存，下次访问重新读文件。"""
        self._formats = None
        self._error = None


# --------------------------------------------------------------------------- #
# Session 组件
# --------------------------------------------------------------------------- #


@_session.marks.component("sources")
@_session.marks.dependencies(ConfigComponent)
class SourcesComponent(Component[SourceCatalog]):
    """数据源视图（``session.get[SourcesComponent]()``）：本地配置 + 插件贡献。

    ``maybe_component[PluginRegistryComponent]()`` 不判 ``plugin.enabled``：
    那是 ``plugin`` 域的知识，本层只关心「拿不拿得到」。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        from lectora.components.plugin.registry import PluginRegistryComponent

        self.session: "Session" = session
        self.value: SourceCatalog = SourceCatalog(
            session.get[ConfigComponent](),
            session.maybe[PluginRegistryComponent]())

    def reload(self) -> None:
        """丢弃缓存（下次访问重新读文件）。"""
        self.value.reset()


@_session.marks.component("formats")
@_session.marks.dependencies(ConfigComponent)
class FormatsComponent(Component[FormatCatalog]):
    """导出格式视图（``session.get[FormatsComponent]()``）：文件 + 插件贡献。"""

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        from lectora.components.plugin.registry import PluginRegistryComponent

        self.session: "Session" = session
        self.value: FormatCatalog = FormatCatalog(
            session.get[ConfigComponent](),
            session.maybe[PluginRegistryComponent]())

    def reload(self) -> None:
        """丢弃缓存（下次访问重新读文件）。"""
        self.value.reset()


__all__ = ["SourceCatalog", "FormatCatalog",
           "SourcesComponent", "FormatsComponent"]
