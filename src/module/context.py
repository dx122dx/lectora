# -*- coding: utf-8 -*-
"""ModuleContext：所有模块共享的执行上下文。

**只有执行现场 + 身份**：vfs / http / 进度 / 重试 / 参数 / 输出目录 /
``access_token``。环境级的东西（assets 根、Library、config、导出目录）不
在这里 —— 它们属于 core 层的 :class:`~src.core.app_context.AppContext`，
模块要访问资源一律走 ``ctx.reader``（公开 API），不直接拼路径、不碰 Library。
"""
from __future__ import annotations
from ..core.session import Session, SessionError

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from ..content.vfs import VFS
from ..core.console import NullSink, ProgressSink, get_logger
from ..core.http import HttpHelper
from ..core.pathjail import make_jail
from ..core.retry import RetryPolicy
from ..json_file import JsonFile
from ..sentinels import UNSET

if TYPE_CHECKING:
    from ..facade import Facade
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
    # 模块自己的 logger：``ctx.log.info(...)`` / ``ctx.log.warning(...)``。
    log: logging.Logger = field(default_factory=lambda: get_logger("module"))

    # spec：模块执行规格（插件自定义结构，自由形态）
    spec: dict[str, Any] = field(default_factory=dict)
    # params：本次执行的用户参数（按各模块的 ParamsSchema 解释，自由形态）
    params: dict[str, Any] = field(default_factory=dict)
    work_dir: str = ""
    lock_dir: Optional[Path] = None
    # 任务私有临时目录（随任务结束删除）；插件侧以受限路径对象下发。
    temp_dir: Optional[Path] = None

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
    def reader(self) -> "Facade":
        if self._uri_cache is None:
            from ..facade import Facade
            # facade **只有身份**（调用者 token），环境由 AppContext 提供
            self._uri_cache = Facade(self.access_token,
                                     registry=Session.current().uri_registry)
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
        from ..facade import FacadeError

        if not self.source_name:
            return None
        ns = (self.source_ns or "builtin").strip() or "builtin"
        rel = f"sources/{ns}:{self.source_name}/constants.json"
        try:
            return self.reader.assets.json(rel)
        except SessionError:          # 只容忍「环境缺失」，不吞解析期错误
            return None
        except FacadeError:           # 常量文件读不到 = 本模块没有常量
            return None

    def save_image(self, data: bytes, cache_key: str) -> Optional[str]:
        """把图片字节写进 ``assets/cache``（走 Facade，用本 ctx 的 token）。

        返回 cache 内的文件名；非图片 / 超限 / 无权限 → ``None``。
        """
        from ..facade import FacadeError

        try:
            return self.reader.assets.save_image(data, cache_key)
        except FacadeError:           # 写不进缓存 = 本次不缓存，不中断流水线
            return None


class PluginContext:
    """插件视图：:class:`ModuleContext` 的**收窄门面**。

    插件模块（``manifest.namespace != builtin``）执行时拿到的是本对象：
    ``vfs`` / ``http`` / ``lock_dir`` / ``out_dir`` 这类 core 层对象不下发，
    模块访问资源一律经 ``ctx.reader``（公开 API + 自己的 token）。这样
    "插件只经公开 API 访问资源"从约定变成执行层面的边界。

    这层是**防误用**（收窄可见面）；进程内隔离由 ``sandbox`` 负责：
    插件代码默认受限编译，``import`` 只认 ``sandbox.proxied`` 名单，
    下划线字段另有 ``__getattribute__`` 与运行期黑名单兜底。
    """

    __slots__ = ("_ctx",)

    # 允许插件访问的能力；其余属性一律 AttributeError（fail-closed）
    _ALLOWED = frozenset({
        "reader", "constants", "save_image",
        "progress", "retry", "log",
        "spec", "params", "work_dir", "temp_dir",
        "source_ns", "source_name", "settings",
    })

    def __init__(self, ctx: ModuleContext) -> None:
        object.__setattr__(self, "_ctx", ctx)

    def __getattribute__(self, name: str) -> Any:
        # __slots__ 的 _ctx 会被默认查找直接命中，绕过下面 fail-closed 的
        # __getattr__；这里先把下划线名统一挡掉，内部一律用
        # object.__getattribute__ 取 _ctx。
        if name.startswith("_"):
            raise AttributeError(
                f"插件上下文不提供 {name!r}：模块请经 ctx.reader 访问资源"
                f"（core 层对象只对内置模块开放）")
        return object.__getattribute__(self, name)

    def __getattr__(self, name: str) -> Any:
        if name not in PluginContext._ALLOWED:
            raise AttributeError(
                f"插件上下文不提供 {name!r}：模块请经 ctx.reader 访问资源"
                f"（core 层对象只对内置模块开放）")
        inner = object.__getattribute__(self, "_ctx")
        if name == "temp_dir":
            path = getattr(inner, "temp_dir", None)
            return make_jail(path) if path is not None else None
        return getattr(inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name not in PluginContext._ALLOWED:
            raise AttributeError(
                f"插件上下文不提供 {name!r}：模块请经 ctx.reader 访问资源"
                f"（core 层对象只对内置模块开放）")
        setattr(object.__getattribute__(self, "_ctx"), name, value)

    def __repr__(self) -> str:
        # 不拼内层 repr：那里带着 token 等身份对象，进日志等于泄露。
        inner = object.__getattribute__(self, "_ctx")
        ns = inner.source_ns or "builtin"
        return f"PluginContext({ns}:{inner.source_name or '?'})"


__all__ = ["ModuleContext", "PluginContext"]

#: 沙箱可见：``ModuleContext`` 只作为类型注解出现（插件模块签名写它），
#: 真实实例由框架以 ``PluginContext`` 收窄后传入；两个类的下划线字段都被
#: ``PluginContext.__getattribute__`` 与运行期黑名单挡着。
__safe__ = ["ModuleContext", "PluginContext"]