# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""ModuleContext：所有模块共享的执行上下文。

**只有执行现场 + 身份**：vfs / http / 进度 / 重试 / 参数 / 输出目录 /
``access_token``，外加装配期传入的资源入口 ``registry``。环境级的东西
（assets 根、Library、config、导出目录）不在这里 —— 模块要访问资源一律走
``ctx.reader``（公开 API），不直接拼路径、不碰 Library。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from lectora.typecheck import FreeDict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Optional, TypeVar, cast

from lectora.components.content.vfs import VFS
from lectora.utils.console import NullSink, ProgressSink, get_logger
from lectora.utils.http import HttpHelper
from lectora.utils.json_file import JsonFile
from lectora.utils.sentinels import UNSET
from lectora.utils.identifier import BUILTIN_NAMESPACE
from .policy import RetryPolicy

if TYPE_CHECKING:
    from lectora.facade import Facade
    from lectora.components.resource.uri import UriRegistry
    from lectora.components.security import TokenLike

_ParamsT = TypeVar("_ParamsT", default=Any)


@dataclass
class ModuleContext(Generic[_ParamsT]):
    """模块执行上下文（完整视图：内置模块用）。

    插件模块执行时拿到的是 :class:`PluginContext` 门面 —— 只暴露
    ``uri`` / 进度 / 日志 / retry / params / 源信息，``vfs`` / ``http`` /
    ``lock_dir`` / ``out_dir`` 这些 core 层对象不下发（防误用，非安全边界）。
    """

    vfs: VFS
    http: HttpHelper
    # 资源访问入口（reader / constants / save_image 都经它分派）。kw_only：
    # 它是装配期注入的依赖，不该挤占调用方按位置传执行现场参数的位置。
    registry: "UriRegistry" = field(kw_only=True)
    progress: ProgressSink = field(default_factory=NullSink)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    # 模块自己的 logger：``ctx.log.info(...)`` / ``ctx.log.warning(...)``。
    log: logging.Logger = field(default_factory=lambda: get_logger("module"))

    # params：本次执行的用户参数；模块写 ``ModuleContext[XxxParams]`` 即可收窄。
    params: _ParamsT = field(default_factory=lambda: cast(_ParamsT, {}))
    work_dir: str = ""
    lock_dir: Optional[Path] = None
    # 任务私有临时目录（随任务结束删除）。
    temp_dir: Optional[Path] = None

    source_ns: str = ""
    source_name: str = ""

    # 插件配置（data/plugins/<ns>.json；由 pipeline 层注入，插件只读）
    settings: FreeDict = field(default_factory=dict)

    # 本次执行持有的 URI 访问 token（由 ROOT 派生；无 → None）
    access_token: Optional["TokenLike"] = None

    out_dir: Optional[Path] = None
    out_name: str = ""

    def __post_init__(self) -> None:
        self._uri_cache: Any = None
        self._constants_cache: Any = UNSET

    @property
    def reader(self) -> "Facade":
        if self._uri_cache is None:
            from lectora.facade import Facade

            # facade **只有身份**（调用者 token），注册表由装配期随 ctx 传入
            self._uri_cache = Facade(self.access_token,
                                     registry=self.registry)
        return self._uri_cache

    @property
    def constants(self) -> Optional["JsonFile"]:
        if self._constants_cache is UNSET:
            self._constants_cache = self._make_constants()
        return self._constants_cache

    def _make_constants(self) -> Optional["JsonFile"]:
        """当前源的常量文件：走 ``assets.json(...)``（已按本 ctx 的 token 鉴权）。

        internal 层不直接拼 Path（布局归 core）：命名在 Facade 里，写回由
        ``JsonFile`` 自己落盘。无来源名 / 读不到 → ``None``。
        """
        from lectora.facade import FacadeError

        if not self.source_name:
            return None
        ns = ((self.source_ns or BUILTIN_NAMESPACE).strip()
              or BUILTIN_NAMESPACE)
        rel = f"sources/{ns}:{self.source_name}/constants.json"
        try:
            return self.reader.assets.json(rel)
        except FacadeError:           # 常量文件读不到 = 本模块没有常量
            return None

    def save_image(self, data: bytes, cache_key: str) -> Optional[str]:
        """把图片字节写进 ``assets/cache``（走 Facade，用本 ctx 的 token）。

        返回 cache 内的文件名；非图片 / 超限 / 无权限 → ``None``。
        """
        from lectora.facade import FacadeError

        try:
            return self.reader.assets.save_image(data, cache_key)
        except FacadeError:           # 写不进缓存 = 本次不缓存，不中断流水线
            return None


class PluginContext(Generic[_ParamsT]):
    """插件视图：:class:`ModuleContext` 的**收窄门面**。

    插件模块（``manifest.namespace != lectora``）执行时拿到的是本对象：
    ``vfs`` / ``http`` / ``lock_dir`` / ``out_dir`` 这类 core 层对象不下发，
    模块访问资源一律经 ``ctx.reader``（公开 API + 自己的 token）。这样
    "插件只经公开 API 访问资源"从约定变成执行层面的边界。

    这层是**防误用**（收窄可见面）：下划线字段由 ``__getattribute__``
    挡掉，插件代码本身仍在宿主进程内以完整 Python 语义执行。
    """

    __slots__ = ("_ctx",)

    # 允许插件访问的能力；其余属性一律 AttributeError（fail-closed）
    _ALLOWED = frozenset({
        "reader", "constants", "save_image",
        "progress", "retry", "log",
        "params", "work_dir", "temp_dir",
        "source_ns", "source_name", "settings",
    })

    def __init__(self, ctx: ModuleContext[_ParamsT]) -> None:
        object.__setattr__(self, "_ctx", ctx)

    def __getattribute__(self, name: str) -> Any:
        # __slots__ 的 _ctx 会被默认查找直接命中，绕过下面 fail-closed 的
        # __getattr__；这里先把下划线名统一挡掉，内部一律用
        # object.__getattribute__ 取 _ctx。
        if name.startswith("_"):
            raise AttributeError(
                f"插件上下文不提供 {name!r}：模块请经 ctx.reader 访问资源")
        return object.__getattribute__(self, name)

    def __getattr__(self, name: str) -> Any:
        if name not in PluginContext._ALLOWED:
            raise AttributeError(
                f"插件上下文不提供 {name!r}：模块请经 ctx.reader 访问资源")
        inner = object.__getattribute__(self, "_ctx")
        return getattr(inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name not in PluginContext._ALLOWED:
            raise AttributeError(
                f"插件上下文不提供 {name!r}：模块请经 ctx.reader 访问资源")
        setattr(object.__getattribute__(self, "_ctx"), name, value)

    def __repr__(self) -> str:
        # 不拼内层 repr：那里带着 token 等身份对象，进日志等于泄露。
        inner = object.__getattribute__(self, "_ctx")
        ns = inner.source_ns or BUILTIN_NAMESPACE
        return f"PluginContext({ns}:{inner.source_name or '?'})"


__all__ = ["ModuleContext", "PluginContext"]