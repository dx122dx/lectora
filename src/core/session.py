# -*- coding: utf-8 -*-
"""Session：进程级唯一入口（懒加载 + LIFO 收尾）。

除 ``config`` / ``args`` 外，一切按调用栈惰性创建：谁先访问谁触发构建，
构建即登记收尾；``close()`` 逆序执行。因此只读命令只碰 ``session.config``
与 ``session.registry``，不会建 VFS、不会取 ROOT token。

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

from ..sentinels import UNSET
from .config import AppConfig, report_problems
from .console import get_logger, setup_logging, shutdown_logging

if TYPE_CHECKING:  # 仅类型：避免 core ↔ content / resource 的循环导入
    from ..content.library import Library
    from ..content.vfs import VFS
    from ..plugin.registry import PluginRegistry
    from ..resource.uri import UriRegistry
    from ..security import SecurityManager, Token, TokenLike
    from ..tasks import Task, TaskManager
    from .app_context import AppContext
    from .config import ConfigError, FormatItem, SourceInfo
    from .types import Chapter


def _empty_args() -> argparse.Namespace:
    return argparse.Namespace()

_log = get_logger("core.session")

#: CLI 的**管理身份**权限：CLI 是进程所有者，要覆盖任意源 / 脚本 / 导出模块
#: 声明的权限（source_permissions 来自插件模块，无法在签发时枚举），因此能力
#: 与 ROOT 等价；区别在身份（runtime、prefix=cli、不落盘、可吊销）。
#: ROOT 只用于派生它（见 :attr:`Session.cli_token`），命令层不再直接使用 ROOT。
CLI_PERMISSIONS = ("*://**",)

#: CLI 的**只读身份**权限：读内容 / 读资源 / 展开 base / 查配置 / 视图。
#: 由 :attr:`Session.cli_token` 派生（不是 ROOT），供 read / browse / export 使用；
#: 写路径（open:// json://）不在这里发：更新源与占位符流水线各自按最小权限
#: 从 cli token 派生自己的 token（见 pipeline/source.py 与 derive_pipeline_token）。
APP_PERMISSIONS = (
    "get://assets/**",
    "get://content/**",
    "url-bases://assets/**",
    "library://content/**",
    "get://config/**",
)

_current: contextvars.ContextVar[Optional["Session"]] = \
    contextvars.ContextVar("session", default=None)

#: 进程级回退：请求线程看不到注入线程的 contextvar，靠这份拿到 Session。
_fallback: Optional["Session"] = None


class SessionError(RuntimeError):
    """未安装 Session 时读取 ``Session.current()``。"""


class Session:
    """进程环境：配置 + 惰性资源 + 收尾栈。

    ``config`` / ``args`` 必建；``registry`` / ``ctx`` / ``tasks`` /
    ``security`` / ``uri_registry`` / ``root_token`` / ``cli_token`` /
    ``app_token`` 全是惰性属性。
    """

    def __init__(self, config: AppConfig, args: "argparse.Namespace | None" = None,
                 *,
                 load_plugins: bool = True,
                 configure_logging: bool = True) -> None:
        self.config: AppConfig = config
        # args 常驻：命令层直接 session.args.xxx，不给 Optional
        self.args: "argparse.Namespace" = (
            args if args is not None else _empty_args())
        self._load_plugins: bool = bool(load_plugins)
        self._lock: threading.RLock = threading.RLock()
        self._stack: list[tuple[str, Callable[[], None]]] = []
        self._closed: bool = False
        self._closing: bool = False
        self._ctx: Optional["AppContext"] = None
        self._registry: Any = UNSET
        self._tasks: Any = UNSET
        self._security: Any = UNSET
        self._uri_registry: Any = UNSET
        self._root_token: Any = UNSET
        self._cli_token: Any = None
        self._app_token: Any = None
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
        # 环境本身没有 close（VFS / Library / UriRegistry 都是纯内存结构）：
        # 丢掉引用即释放；顺手清掉 sources/formats 缓存。
        with self._lock:
            if self._ctx is not None:
                self._ctx.reload()
            self._ctx = None
            self._registry = UNSET
            self._tasks = UNSET
            self._security = UNSET
            self._uri_registry = UNSET
            self._root_token = UNSET
            self._cli_token = None
            self._app_token = None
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
        return self.config.project_root

    @property
    def data_dir(self) -> Path:
        ctx = self._ctx
        return ctx.data_dir if ctx is not None else self.config.data_dir

    @property
    def assets_dir(self) -> Path:
        ctx = self._ctx
        return ctx.assets_dir if ctx is not None else self.config.snapshot.assets

    @property
    def lock_dir(self) -> Path:
        ctx = self._ctx
        return ctx.lock_dir if ctx is not None else self.config.data_dir / "lock"

    @property
    def tasks_dir(self) -> Path:
        ctx = self._ctx
        return ctx.tasks_dir if ctx is not None else self.config.snapshot.tasks.dir

    # ------------------------------------------------------------------ #
    # 惰性资源
    # ------------------------------------------------------------------ #

    @property
    def registry(self) -> Optional["PluginRegistry"]:
        """插件注册表（``load_plugins=False`` 的会话给 ``None``）。"""
        self._ensure_open()
        with self._lock:
            if self._registry is UNSET:
                if (not self._load_plugins
                        or not self.config.snapshot.plugin.enabled):
                    self._registry = None
                else:
                    from ..plugin import load_plugins
                    self._registry = load_plugins(self.config)
            return self._registry

    @property
    def security(self) -> "SecurityManager":
        self._ensure_open()
        with self._lock:
            if self._security is UNSET:
                from ..security import SecurityManager
                self._security = SecurityManager(
                    persist_path=self.config.data_dir / "lock" / "tokens.json")
            return self._security

    @property
    def root_token(self) -> Optional["TokenLike"]:
        """启动级 ROOT（一次性取走，随后缓存）。

        **只作为派生根**：命令层不要直接读它，用 :attr:`cli_token` /
        :attr:`app_token`。它留在 ``Session`` / ``AppContext`` 里，供
        ``cli_token`` 与启动级操作派生。
        """
        self._ensure_open()
        with self._lock:
            if self._root_token is UNSET:
                self._root_token = self.security.take_root()
            return self._root_token

    @property
    def cli_token(self) -> "Token":
        """CLI 管理身份（由 ROOT 派生一次，SecurityManager 重置后重派生）。

        能力与 ROOT 等价（见 :data:`CLI_PERMISSIONS`），但身份独立：
        ``runtime:cli/...``、不落盘、可吊销；命令层的写/管理路径用它。
        """
        self._ensure_open()
        with self._lock:
            sec = self.security
            if self._cli_token is not None and sec.lookup(self._cli_token) is not None:
                return self._cli_token
            from ..security import TokenKind
            root = self.root_token
            if root is None:
                raise SessionError("ROOT token 缺失：无法派生 CLI 管理身份")
            self._cli_token = sec.derive(
                root, CLI_PERMISSIONS, kind=TokenKind.RUNTIME,
                prefix="cli", note="internal:cli")
            return self._cli_token

    @property
    def app_token(self) -> "Token":
        """CLI 只读身份（``cli_token`` 的子 token）。

        读路径（read / browse / export）用它，避免整条命令链都拿管理身份。
        """
        self._ensure_open()
        with self._lock:
            sec = self.security
            if self._app_token is not None and sec.lookup(self._app_token) is not None:
                return self._app_token
            from ..security import TokenKind
            self._app_token = sec.derive(
                self.cli_token, APP_PERMISSIONS, kind=TokenKind.RUNTIME,
                prefix="app", note="internal:app")
            return self._app_token

    @property
    def tasks(self) -> "TaskManager":
        self._ensure_open()
        with self._lock:
            if self._tasks is UNSET:
                from ..tasks import (TaskManager, default_task_policy,
                                    task_policy_from_config)
                policy = (task_policy_from_config(self.config)
                          or default_task_policy())
                mgr = TaskManager(policy=policy)
                self._tasks = mgr
                self.register("tasks", mgr.close)
            return self._tasks

    @property
    def uri_registry(self) -> "UriRegistry":
        self._ensure_open()
        with self._lock:
            if self._uri_registry is UNSET:
                from ..resource.runners import register_builtin_runners
                from ..resource.uri import UriRegistry
                reg = UriRegistry()
                register_builtin_runners(reg)
                self._uri_registry = reg
            return self._uri_registry

    @property
    def plugin_registry(self) -> Optional["PluginRegistry"]:
        """``session.registry`` 的语境别名（源流水线 / 渲染侧读它）。"""
        return self.registry

    @property
    def ctx(self) -> "AppContext":
        """运行期环境（首次访问才建 Library / VFS / 取 ROOT）。"""
        self._ensure_open()
        with self._lock:
            if self._ctx is None:
                self._ctx = self._build_ctx()
            return self._ctx

    def _build_ctx(self) -> "AppContext":
        from functools import partial

        from ..content.library import Library
        from ..module.registry import get_module
        from .app_context import AppContext

        # 身份自上而下传：占位符回调捕获 CLI 身份，不在回调里回查 Session。
        lib = Library(self.config,
                      plugin_resolver=get_module,
                      placeholder_runner=partial(
                          _placeholder_runner, token=self.cli_token),
                      uri_registry=self.uri_registry)
        ctx = AppContext.from_config(
            self.config, lib,
            plugin_registry=self.registry,
        )
        self._warn_legacy_exports()
        return ctx

    def _warn_legacy_exports(self) -> None:
        if self._legacy_warned:
            return
        self._legacy_warned = True
        legacy = self.project_root / "exports"
        if legacy.is_dir():
            _log.info("检测到旧导出目录 %s；已改用 %s，可手动删除旧目录",
                      legacy, self.tasks_dir / "product")

    # ctx 访问器代理（懒惰指向 ctx；不复制状态）
    @property
    def vfs(self) -> "VFS":
        return self.ctx.vfs

    @property
    def lib(self) -> "Library":
        return self.ctx.lib

    def sources(self) -> list["SourceInfo"]:
        return self.ctx.sources()

    def sources_error(self) -> Optional["ConfigError"]:
        return self.ctx.sources_error()

    def require_sources(self) -> list["SourceInfo"]:
        return self.ctx.require_sources()

    def formats(self) -> list["FormatItem"]:
        return self.ctx.formats()

    def formats_error(self) -> Optional["ConfigError"]:
        return self.ctx.formats_error()

    def require_formats(self) -> list["FormatItem"]:
        return self.ctx.require_formats()

    def find_format(self, name: str) -> Optional["FormatItem"]:
        return self.ctx.find_format(name)

    def reload(self) -> None:
        if self._ctx is not None:
            self._ctx.reload()


# --------------------------------------------------------------------------- #
# 安装 / 读取
# --------------------------------------------------------------------------- #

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


# --------------------------------------------------------------------------- #
# placeholder runner（VFS 首次读取占位章节时触发）
# --------------------------------------------------------------------------- #

def _placeholder_runner(chapter: "Chapter", work_dir: str, *,
                        token: "TokenLike") -> None:
    from ..module.registry import get_module
    from ..pipeline import load_pipeline_file, run_subpipeline

    sess = current()
    ctx = sess.ctx
    log = get_logger("placeholder")
    task = sess.tasks.create(
        "placeholder", work_dir, title=f"加载 {work_dir}",
        token=token, render=True)

    def _run(t: "Task") -> None:
        pf = load_pipeline_file(chapter, sess.data_dir)
        log.debug("占位符加载 rel=%s pipeline=%s token=%s",
                  work_dir, pf.steps, bool(pf.token))
        run_subpipeline(
            pf.steps, work_dir, ctx.vfs,
            sink=t.sink,
            lock_dir=sess.lock_dir,
            registry=ctx.plugin_registry,
            token=pf.token,
            cancel=t.check_cancel,
            temp_dir=t.temp_dir(),
        )

    sess.tasks.submit(task, _run)
    # VFS.read 是同步契约：提交后必须等到结束再返回章节
    snap = task.wait()
    if snap.get("state") != "done":
        err = snap.get("error") or snap.get("state")
        log.error("占位符加载失败 rel=%s: %s", work_dir, err)
        raise RuntimeError(err)
    log.debug("占位符加载完成 rel=%s", work_dir)


__all__ = [
    "Session", "SessionError", "APP_PERMISSIONS", "CLI_PERMISSIONS",
    "install_session", "current", "maybe_current", "reset_session",
    "session_scope",
]
