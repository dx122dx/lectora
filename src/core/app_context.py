# -*- coding: utf-8 -*-
"""AppContext：进程级运行环境（**不含身份**）。

三层模型里的 core 层资产：

    core      AppContext —— 进程级环境（目录 / VFS / Library / config /
              启动级 ROOT token / 插件注册表 / 数据源与格式缓存），由 CLI
              启动时注入，contextvar 传播
    internal  module / plugin / pipeline —— 只用 URI 访问资源
    external  server —— 只做 HTTP →「URI + cookie token」的翻译

请求级身份（token）是**调用链级**的：「谁调用就用谁的 token」，显式传参。
AppContext 里只放**启动级**的 ROOT token（所有 token 的派生源）—— 启动级
容器不装请求级状态。

用法::

    with app_context(AppContext.from_config(config, lib, ...)):  # CLI 启动注入一次
        env = AppContext.current()                              # core / origin 内部读取

未注入时 ``AppContext.current()`` 抛 ``AppContextError``（fail-fast，
不给隐式默认值）。
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generator, Optional

from .config import (ConfigError, SourceInfo, collect_formats,
                     collect_sources, find_format)
from .console import get_logger

if TYPE_CHECKING:  # 仅类型：避免 core → content 的循环导入
    from ..content.library import Library
    from ..content.vfs import VFS
    from ..security import TokenLike
    from .config import AppConfig

_log = get_logger("core.app_context")

_current: contextvars.ContextVar[Optional["AppContext"]] = \
    contextvars.ContextVar("app_context", default=None)

# 进程级回退：**线程不继承 contextvar**（ThreadingHTTPServer 的每个请求都
# 在新线程里跑），所以 ``install_app_context`` 同时在这里放一份，
# ``current()`` 在「本线程没有显式作用域」时用它。显式作用域仍优先。
_fallback: Optional["AppContext"] = None


class AppContextError(RuntimeError):
    """未注入 AppContext 时读取 ``AppContext.current()``。"""


@dataclass
class _CatalogState:
    """``data/sources.json`` / ``data/exports.json`` 的惰性缓存。

    ``AppContext`` 是 frozen dataclass，缓存只能挂在这个**可变容器**上。
    """

    sources: Optional[list[SourceInfo]] = None
    sources_error: Optional[ConfigError] = None
    formats: Optional[list[dict]] = None
    formats_error: Optional[ConfigError] = None


@dataclass(frozen=True, slots=True)
class AppContext:
    """进程级环境。全部字段在构造时确定。

    ``root_token`` 是唯一的身份类字段：ROOT 不是请求级身份，而是**启动级
    能力**（所有 token 的派生源），因此随环境一起注入；请求级身份（browse
    cookie / pipeline token / 调用链上的 token）仍显式传参，不进这里。
    """

    data_dir: Path
    assets_dir: Path
    lock_dir: Path
    tasks_dir: Path
    vfs: "VFS"
    lib: "Library"
    config: "AppConfig"
    root_token: Optional["TokenLike"] = None
    plugin_registry: Any = None
    _catalog: "_CatalogState" = field(
        default_factory=_CatalogState, compare=False, repr=False)

    def __post_init__(self) -> None:
        # frozen dataclass 的字段归一化：str / 相对路径统一成绝对路径
        for f in ("data_dir", "assets_dir", "lock_dir", "tasks_dir"):
            object.__setattr__(self, f, Path(getattr(self, f)).expanduser())

    # ---- 读取 ---- #

    @classmethod
    def current(cls) -> "AppContext":
        """当前运行环境；未注入 → ``AppContextError``。

        取值顺序：本线程的显式作用域（``app_context``）→ 进程级回退
        （``install_app_context``，供不继承 contextvar 的线程使用）。
        """
        ctx = _current.get()
        if ctx is None:
            ctx = _fallback
        if ctx is None:
            raise AppContextError(
                "AppContext 未注入（core 层环境缺失）：CLI 启动时需经 "
                "app_context() / install_app_context() 注入")
        return ctx

    @classmethod
    def maybe_current(cls) -> Optional["AppContext"]:
        """没有就返回 ``None``（用于「有环境就用，没有就报错」的边缘路径）。"""
        return _current.get() or _fallback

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
                    plugin_registry: Any = None,
                    root_token: Optional["TokenLike"] = None) -> "AppContext":
        """由 ``AppConfig`` + 已装配好的 ``Library`` 构造环境。

        ROOT token 的来源（唯一入口，按序取第一个可用的）：

        1. 显式传入的 ``root_token``；
        2. **进程内已有环境**的 ``root_token``（重装环境不重取）；
        3. 否则 ``SecurityManager.take_root()`` —— **一次性取走**，取后
           manager 再无取得它的途径（懒 import 避免 core → security 依赖）。
        """
        root = root_token
        if root is None:
            prev = cls.maybe_current()
            root = prev.root_token if prev is not None else None
        if root is None:
            from ..security import get_default_security
            root = get_default_security().take_root()
        return cls(
            data_dir=config.data_dir,
            assets_dir=lib.assets_dir,
            lock_dir=config.data_dir / "lock",
            tasks_dir=config.snapshot.tasks.dir,
            vfs=lib.vfs,
            lib=lib,
            config=config,
            root_token=root,
            plugin_registry=plugin_registry,
        )

    # ------------------------------------------------------------------ #
    # sources
    # ------------------------------------------------------------------ #

    def sources(self) -> list[SourceInfo]:
        state = self._catalog
        if state.sources is None:
            try:
                base = collect_sources(self.config.snapshot.sources,
                                       self.plugin_registry)
                state.sources_error = None
            except ConfigError as e:
                state.sources_error = e
                base = []
            state.sources = base
        return state.sources

    def sources_error(self) -> Optional[ConfigError]:
        self.sources()
        return self._catalog.sources_error

    def require_sources(self) -> list[SourceInfo]:
        err = self.sources_error()
        if err is not None:
            raise err
        return self.sources()

    # ------------------------------------------------------------------ #
    # formats
    # ------------------------------------------------------------------ #

    def formats(self) -> list[dict]:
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

    def require_formats(self) -> list[dict]:
        err = self.formats_error()
        if err is not None:
            raise err
        return self.formats()

    def find_format(self, name: str) -> Optional[dict]:
        return find_format(self.require_formats(), name)

    # ------------------------------------------------------------------ #
    # 重载
    # ------------------------------------------------------------------ #

    def reload(self) -> None:
        """丢弃 sources / formats 的缓存（下次访问重新读文件）。"""
        state = self._catalog
        state.sources = None
        state.sources_error = None
        state.formats = None
        state.formats_error = None


@contextmanager
def app_context(ctx: AppContext) -> Generator[AppContext, None, None]:
    """进入 AppContext 作用域（退出时恢复上一层）。

    推荐用于显式作用域（测试 / 子流程）；进程级一次性注入用
    :func:`install_app_context`。
    """
    token = _current.set(ctx)
    try:
        yield ctx
    finally:
        _current.reset(token)


def install_app_context(ctx: AppContext) -> AppContext:
    """进程级注入（CLI 启动序列调用一次；不 recover 到旧值）。

    同时写**进程级回退**：请求线程看不到注入线程的 contextvar，靠这份
    回退拿到环境。
    """
    global _fallback
    prev = _current.get() or _fallback
    if prev is not None and prev is not ctx:
        _log.debug("AppContext 被替换：old=%s new=%s", prev, ctx)
    _fallback = ctx
    _current.set(ctx)
    return ctx


def reset_app_context() -> None:
    """清空当前 AppContext（测试用）：作用域 + 进程级回退。"""
    global _fallback
    _fallback = None
    _current.set(None)


__all__ = [
    "AppContext", "AppContextError",
    "app_context", "install_app_context", "reset_app_context",
]
