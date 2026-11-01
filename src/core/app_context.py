# -*- coding: utf-8 -*-
"""AppContext：运行期环境值对象（**不含身份**）。

三层模型里的 core 层资产：

    core      AppContext —— 运行期环境（目录 / VFS / Library / config /
              插件注册表 / 数据源与格式缓存）
    internal  module / plugin / pipeline —— 只用 URI 访问资源
    external  server —— 只做 HTTP →「URI + cookie token」的翻译

**进程级入口是 :mod:`src.core.session`，不是本模块**：谁安装、何时构建、
按什么顺序收尾都由 Session 决定；这里只描述「环境长什么样」，并提供
sources / formats 的惰性缓存。

**身份不进 AppContext**：ROOT / cli / app token 都由 ``Session`` 持有，
调用方自上而下显式传参；AppContext 只装环境值。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from .config import (ConfigError, FormatItem, SourceInfo, collect_formats,
                     find_format)
from .paths import Paths
from .source_catalog import SourceCatalog

if TYPE_CHECKING:  # 仅类型：避免 core → content 的循环导入
    from ..content.library import Library
    from .identifier import Identifier
    from .registry_domain import RegistryDomain
    from ..content.vfs import VFS
    from .config import AppConfig


@dataclass
class _CatalogState:
    """``data/sources.json`` / ``data/exports.json`` 的惰性缓存。

    ``AppContext`` 是 frozen dataclass，缓存只能挂在这个**可变容器**上。
    """

    sources: Optional[SourceCatalog] = None
    formats: Optional[list[FormatItem]] = None
    formats_error: Optional[ConfigError] = None


@dataclass(frozen=True, slots=True)
class AppContext:
    """进程级环境。全部字段在构造时确定。

    **不含身份**：ROOT / cli / app token 由 ``Session`` 持有，调用方显式
    传参；请求级身份（browse cookie / pipeline token / 调用链上的 token）
    同样不进这里。
    """

    data_dir: Path
    assets_dir: Path
    lock_dir: Path
    tasks_dir: Path
    vfs: "VFS"
    lib: "Library"
    config: "AppConfig"
    plugin_registry: Any = None
    _catalog: "_CatalogState" = field(
        default_factory=_CatalogState, compare=False, repr=False)

    def __post_init__(self) -> None:
        # frozen dataclass 的字段归一化：str / 相对路径统一成绝对路径
        for f in ("data_dir", "assets_dir", "lock_dir", "tasks_dir"):
            object.__setattr__(self, f, Path(getattr(self, f)).expanduser())

    # ---- 派生 ---- #

    def replace(self, **fields: Any) -> "AppContext":
        """派生一个改动过部分字段的环境（frozen dataclass）。

        缓存不随派生复制：新环境重新惰性加载 sources / formats。
        """
        from dataclasses import replace as dc_replace

        fields.setdefault("_catalog", _CatalogState())
        return dc_replace(self, **fields)

    def replace_lib(self, lib: "Library") -> "AppContext":
        """派生一个替换了 lib 的环境（VFS 已绑好 runner 的场景）。"""
        return self.replace(lib=lib)

    # ---- 构造 ---- #

    @classmethod
    def from_config(cls, config: "AppConfig", lib: "Library", *,
                    plugin_registry: Any = None) -> "AppContext":
        """由 ``AppConfig`` + 已装配好的 ``Library`` 构造环境（不含身份）。"""
        return cls(
            data_dir=config.data_dir,
            assets_dir=lib.assets_dir,
            lock_dir=Paths.from_config(config).lock_dir,
            tasks_dir=config.snapshot.tasks.dir,
            vfs=lib.vfs,
            lib=lib,
            config=config,
            plugin_registry=plugin_registry,
        )

    # ------------------------------------------------------------------ #
    # sources
    # ------------------------------------------------------------------ #

    def _source_catalog(self) -> SourceCatalog:
        """配置层加载器（惰性创建；``reload()`` 后重建）。"""
        state = self._catalog
        if state.sources is None:
            state.sources = SourceCatalog(self.config, self.plugin_registry)
        return state.sources

    def sources(self) -> list[SourceInfo]:
        return self._source_catalog().sources()

    def sources_error(self) -> Optional[ConfigError]:
        return self._source_catalog().error()

    def tags(self) -> "RegistryDomain[Identifier]":
        """标签域（tag → 源 id），随 ``reload()`` 重建。"""
        return self._source_catalog().tags()

    def require_sources(self) -> list[SourceInfo]:
        err = self.sources_error()
        if err is not None:
            raise err
        return self.sources()

    # ------------------------------------------------------------------ #
    # formats
    # ------------------------------------------------------------------ #

    def formats(self) -> list[FormatItem]:
        state = self._catalog
        if state.formats is None:
            try:
                base = collect_formats(self.config.snapshot.export_config,
                                       self.plugin_registry)
                state.formats_error = None
            except ConfigError as e:
                state.formats_error = e
                base = []
            state.formats = base
        return state.formats

    def formats_error(self) -> Optional[ConfigError]:
        self.formats()
        return self._catalog.formats_error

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
        """丢弃 sources / formats 的缓存（下次访问重新读文件）。"""
        state = self._catalog
        state.sources = None
        state.formats = None
        state.formats_error = None


__all__ = ["AppContext"]
