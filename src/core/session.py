# -*- coding: utf-8 -*-
"""Session：进程级唯一入口（资源表 + 懒加载 + LIFO 收尾）。

``config`` / ``paths`` / ``args`` 在构造时确定；其余资源由
:data:`core.resources.RESOURCES` 声明，首次访问才创建并登记收尾，``close()``
逆序执行。因此只读命令只碰配置与轻量资源，不会建 VFS。

安装语义沿用 ``contextvar + 进程级回退``：``ThreadingHTTPServer`` 的请求
线程不继承 contextvar，靠 ``_fallback`` 取到同一个 Session。
"""
from __future__ import annotations

import argparse
import contextvars
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Generator, Optional

from . import resources
from .config import AppConfig, report_problems
from .console import get_logger, setup_logging, shutdown_logging
from .paths import Paths

if TYPE_CHECKING:  # 仅类型：避免 core ↔ content / resource 的循环导入
    from ..content.vfs import VFS
    from ..security import TokenLike
    from ._session_resources import SessionResources as _SessionResources
    from .config import ConfigError, FormatItem, SourceInfo
else:
    _SessionResources = object


def _empty_args() -> argparse.Namespace:
    return argparse.Namespace()

_log = get_logger("core.session")

_current: contextvars.ContextVar[Optional["Session"]] = \
    contextvars.ContextVar("session", default=None)

#: 进程级回退：请求线程看不到注入线程的 contextvar，靠这份拿到 Session。
_fallback: Optional["Session"] = None


class SessionError(RuntimeError):
    """未安装 Session 时读取 ``Session.current()``。"""


class Session(_SessionResources):
    """进程环境：配置 + 惰性资源 + 收尾栈。

    ``config`` / ``paths`` / ``args`` 在构造时确定；其余资源由
    :data:`core.resources.RESOURCES` 声明，首次访问才创建并登记收尾。
    """

    def __init__(self, config: AppConfig, args: "argparse.Namespace | None" = None,
                 *,
                 configure_logging: bool = True,
                 library_token: "TokenLike | None" = None) -> None:
        self.config: AppConfig = config
        # 目录布局由配置派生：全部路径拼写只在 Paths 里出现一次
        self.paths: Paths = Paths.from_config(config)
        # args 常驻：命令层直接 session.args.xxx，不给 Optional
        self.args: "argparse.Namespace" = (
            args if args is not None else _empty_args())
        self._lock: threading.RLock = threading.RLock()
        self._stack: list[tuple[str, Callable[[], None]]] = []
        self._closed: bool = False
        self._closing: bool = False
        self._resources: dict[str, Any] = {}
        # 占位符流水线的装配输入：取一次即清空，不是身份入口（见 resources）
        self._library_token: "TokenLike | None" = library_token
        self._legacy_warned: bool = False

        if configure_logging:
            setup_logging(config.snapshot.log.level, config.snapshot.log.file,
                          config.snapshot.log.stream)
            self.register("logging", shutdown_logging)

        # 配置诊断在日志就绪后才报：否则只会走 lastResort（裸文本、无格式）
        report_problems(config.problems)

    # ------------------------------------------------------------------ #
    # 读取
    # ------------------------------------------------------------------ #

    @classmethod
    def current(cls) -> "Session":
        """当前 Session；未安装 → ``SessionError``。"""
        return current()

    @classmethod
    def maybe_current(cls) -> Optional["Session"]:
        return maybe_current()

    # ------------------------------------------------------------------ #
    # 收尾栈
    # ------------------------------------------------------------------ #

    def register(self, name: str, close: Callable[[], None]) -> None:
        """登记一个收尾动作（后登记的先执行）。

        已收尾的 Session 上再登记 = 立刻执行，绝不把资源挂在死栈上。
        """
        with self._lock:
            if not (self._closed or self._closing):
                self._stack.append((name, close))
                return
        try:
            close()
        except Exception as e:  # noqa: BLE001
            _log.warning("收尾 %s 失败：%s", name, e)

    def close(self) -> None:
        """按创建顺序的逆序收尾（幂等）；收尾后资源不再可读，也不再重建。

        收尾期间（``_closing``）资源仍可读：任务取消要用到 security / tasks，
        提前置空会让它们在半关闭的 Session 上重新造一份。全部跑完才置
        ``_closed`` 并清字段，此后惰性属性一律 ``SessionError``。
        """
        with self._lock:
            if self._closed or self._closing:
                return
            self._closing = True
            stack = list(reversed(self._stack))
            self._stack.clear()
        for name, fn in stack:
            try:
                fn()
            except Exception as e:  # noqa: BLE001 —— 收尾逐项兜底，不掩盖其它项
                _log.warning("收尾 %s 失败：%s", name, e)
        # 资源自己的 clean 已在收尾栈里执行；这里只丢引用并清缓存。
        with self._lock:
            self._resources.clear()
            self._library_token = None
            self._closing = False
            self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise SessionError("Session 已收尾：不能再创建运行期资源")

    # ------------------------------------------------------------------ #
    # 基础代理（不构建 ctx）
    # ------------------------------------------------------------------ #

    @property
    def project_root(self) -> Path:
        return self.paths.project_root

    @property
    def data_dir(self) -> Path:
        return self.paths.data_dir

    @property
    def assets_dir(self) -> Path:
        return self.paths.assets_dir

    @property
    def lock_dir(self) -> Path:
        return self.paths.lock_dir

    @property
    def tasks_dir(self) -> Path:
        return self.paths.tasks_dir

    # ------------------------------------------------------------------ #
    # 惰性资源
    # ------------------------------------------------------------------ #

    def set_library_token(self, token: "TokenLike | None") -> None:
        """由启动序列注入占位符身份（内容库建好后不能再注入）。"""
        with self._lock:
            if "library" in self._resources:
                raise SessionError(
                    "内容库已建：占位符身份只能在建 VFS 之前注入")
            self._library_token = token

    def _take_library_token(self) -> Optional["TokenLike"]:
        """取走占位符身份的装配输入（**一次**，随后清空）。

        它不是身份入口：不回查、不可重复读取，只在 :class:`Library` 的
        runner 闭包里留存。ROOT 与命令身份都不在这里。
        """
        with self._lock:
            token, self._library_token = self._library_token, None
            return token

    @property
    def vfs(self) -> "VFS":
        """内容库的 VFS（首次访问才建 Library / VFS）。"""
        return self.library.vfs

    def sources(self) -> list["SourceInfo"]:
        return self.catalog.sources()

    def sources_error(self) -> Optional["ConfigError"]:
        return self.catalog.sources_error()

    def require_sources(self) -> list["SourceInfo"]:
        return self.catalog.require_sources()

    def formats(self) -> list["FormatItem"]:
        return self.catalog.formats()

    def formats_error(self) -> Optional["ConfigError"]:
        return self.catalog.formats_error()

    def require_formats(self) -> list["FormatItem"]:
        return self.catalog.require_formats()

    def find_format(self, name: str) -> Optional["FormatItem"]:
        return self.catalog.find_format(name)

    def reload(self) -> None:
        """丢弃已建资源的缓存（不触发未建资源）。"""
        resources.reload_all(self)


# --------------------------------------------------------------------------- #
# 安装 / 读取
# --------------------------------------------------------------------------- #

resources.install(Session)

def install_session(session: Session) -> Optional[Session]:
    """进程级安装（同时写 contextvar 与回退）。返回被替换的 Session。"""
    global _fallback
    prev = _current.get() or _fallback
    _fallback = session
    _current.set(session)
    return prev


def current() -> Session:
    """当前 Session；未安装 → ``SessionError``（fail-fast）。"""
    sess = _current.get() or _fallback
    if sess is None:
        raise SessionError(
            "Session 未安装：CLI 入口需经 session_scope()/install_session() 注入")
    return sess


def maybe_current() -> Optional[Session]:
    return _current.get() or _fallback


def reset_session() -> None:
    global _fallback
    _fallback = None
    _current.set(None)


@contextmanager
def session_scope(session: Session, *,
                  global_fallback: bool = False) -> Generator[Session, None, None]:
    """安装 → 执行 → 收尾；退出时恢复上一层（支持嵌套）。

    ``global_fallback=True`` 同时写进程级回退（CLI 用：HTTP 请求线程不继承
    contextvar）；默认只切本线程作用域（测试 / 子流程）。
    """
    global _fallback
    token = _current.set(session)
    prev = _fallback
    if global_fallback:
        _fallback = session
    try:
        yield session
    finally:
        if global_fallback:
            _fallback = prev
        _current.reset(token)
        session.close()


__all__ = [
    "Session", "SessionError",
    "install_session", "current", "maybe_current", "reset_session",
    "session_scope",
]
