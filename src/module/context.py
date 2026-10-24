# -*- coding: utf-8 -*-
"""ModuleContext：所有模块共享的执行上下文。

**只有执行现场 + 身份**：vfs / http / 进度 / 重试 / 参数 / 输出目录 /
``access_token``。环境级的东西（assets 根、Library、config、导出目录）不
在这里 —— 它们属于 core 层的 :class:`~src.core.app_context.AppContext`，
模块要访问资源一律走 ``ctx.uri``（内部 URI），不直接拼路径、不碰 Library。
"""
from __future__ import annotations
from ..core.session import Session, SessionError

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from ..content.vfs import VFS
from ..core.console import NullSink, ProgressSink
from ..core.http import HttpHelper
from ..core.retry import RetryPolicy
from ..json_file import JsonFile
from ..sentinels import UNSET

if TYPE_CHECKING:
    from ..resource.uri import UriFacade
    from ..security import TokenLike


@dataclass
class ModuleContext:
    """模块执行上下文（完整视图：内置模块用）。

    插件模块执行时拿到的是 :class:`PluginContext` 门面 —— 只暴露
    ``uri`` / 进度 / 日志 / retry / params / 源信息，``vfs`` / ``http`` /
    ``lock_dir`` / ``out_dir`` 这些 core 层对象不下发（防误用，非安全边界）。
    """

    vfs: VFS
    http: HttpHelper
    progress: ProgressSink = field(default_factory=NullSink)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    log: Callable[[str], None] = print

    # spec：模块执行规格（插件自定义结构，自由形态）
    spec: dict[str, Any] = field(default_factory=dict)
    # params：本次执行的用户参数（按各模块的 ParamsSchema 解释，自由形态）
    params: dict[str, Any] = field(default_factory=dict)
    work_dir: str = ""
    lock_dir: Optional[Path] = None

    source_ns: str = ""
    source_name: str = ""

    # 插件配置（data/plugins/<ns>.json；由 pipeline 层注入，插件只读）
    settings: dict[str, Any] = field(default_factory=dict)

    # 本次执行持有的 URI 访问 token（由 ROOT 派生；无 → None）
    access_token: Optional["TokenLike"] = None

    out_dir: Optional[Path] = None
    out_name: str = ""

    def __post_init__(self) -> None:
        self._uri_cache: Any = None
        self._constants_cache: Any = UNSET

    @property
    def uri(self) -> "UriFacade":
        if self._uri_cache is None:
            from ..resource.uri import UriFacade
            # facade **只有身份**（调用者 token），环境由 AppContext 提供
            self._uri_cache = UriFacade(Session.current().uri_registry,
                                        self.access_token)
        return self._uri_cache

    @property
    def constants(self) -> Optional["JsonFile"]:
        if self._constants_cache is UNSET:
            self._constants_cache = self._make_constants()
        return self._constants_cache

    def _make_constants(self) -> Optional["JsonFile"]:
        """当前源的常量文件：走 ``json://assets/sources/<ns>:<name>/``。

        internal 层不直接拼 Path（布局归 core）：命名在 URI 里，写回由
        ``JsonFile`` 自己落盘。无 token / 无来源名 → ``None``。
        """
        if not self.source_name:
            return None
        ns = (self.source_ns or "builtin").strip() or "builtin"
        rel = f"assets/sources/{ns}:{self.source_name}/constants.json"
        try:
            facade = self.uri
        except SessionError:          # 只容忍「环境缺失」，不吞解析期错误
            return None
        resp = facade.send("json", rel)
        if not resp.ok or not isinstance(resp.data, JsonFile):
            return None
        return resp.data

    def save_image(self, data: bytes, cache_key: str) -> Optional[str]:
        """把图片字节写进 ``assets/cache``（**走 URI**，用本 ctx 的 token）。

        返回 cache 内的文件名；非图片 / 超限 / 无权限 → ``None``。
        """
        from ..resource.asset import image_cache_name

        name = image_cache_name(data, cache_key)
        if not name:
            return None
        resp = self.uri.send("open", f"assets/cache/{name}", mode="wb")
        if not resp.ok:
            return None
        with resp.data as f:
            f.write(data)
        return name


class PluginContext:
    """插件视图：:class:`ModuleContext` 的**收窄门面**。

    插件模块（``manifest.namespace != builtin``）执行时拿到的是本对象：
    ``vfs`` / ``http`` / ``lock_dir`` / ``out_dir`` 这类 core 层对象不下发，
    模块访问资源一律经 ``ctx.uri``（内部 URI + 自己的 token）。这样
    "插件只用 URI"从约定变成执行层面的边界。

    注意：这是**防误用**，不是安全边界 —— 进程内的插件仍可 ``import src``
    绕过。
    """

    __slots__ = ("_ctx",)

    # 允许插件访问的能力；其余属性一律 AttributeError（fail-closed）
    _ALLOWED = frozenset({
        "uri", "constants", "save_image",
        "progress", "retry", "log",
        "spec", "params", "work_dir",
        "source_ns", "source_name", "settings",
    })

    def __init__(self, ctx: ModuleContext) -> None:
        object.__setattr__(self, "_ctx", ctx)

    def __getattr__(self, name: str) -> Any:
        if name not in PluginContext._ALLOWED:
            raise AttributeError(
                f"插件上下文不提供 {name!r}：模块请经 ctx.uri 访问资源"
                f"（core 层对象只对内置模块开放）")
        return getattr(object.__getattribute__(self, "_ctx"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name not in PluginContext._ALLOWED:
            raise AttributeError(
                f"插件上下文不提供 {name!r}：模块请经 ctx.uri 访问资源"
                f"（core 层对象只对内置模块开放）")
        setattr(object.__getattribute__(self, "_ctx"), name, value)

    def __repr__(self) -> str:
        return f"PluginContext({object.__getattribute__(self, '_ctx')!r})"


__all__ = ["ModuleContext", "PluginContext"]