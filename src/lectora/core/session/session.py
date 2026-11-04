# -*- coding: utf-8 -*-
"""Session：进程级唯一入口（组件注册表 + 懒加载 + LIFO 收尾）。

``boot`` / ``params`` / ``args`` 在构造时确定；组件由 :mod:`.marks` 的
``@component`` 声明、``register`` 注册，首次访问才创建并登记收尾，
``close()`` 逆序执行。``bootstrap=True`` 的组件在构造期立即创建，因此
只读命令也只碰配置这类必需资源，不会建 VFS。

组件由**入口**（CLI / 测试夹具）提前导入完成注册，``Session.__init__``
只把「当前已注册的字段」装成惰性属性 —— 本模块不导入任何 Component，
``core.session`` 因此不反向依赖上层。

安装语义沿用 ``contextvar + 进程级回退``：``ThreadingHTTPServer`` 的请求
线程不继承 contextvar，靠 ``_fallback`` 取到同一个 Session。
"""
from __future__ import annotations

import argparse
import contextvars
import threading
from contextlib import contextmanager
from functools import partial
from typing import (TYPE_CHECKING, Any, Callable, Generator, Literal, Optional,
                    overload)

from lectora.utils.console import get_logger

from ..bootstrap import Boot, ComponentParams
from . import marks
from .bound import SessionBound, SessionError

if TYPE_CHECKING:  # 仅类型：模块内签名自用，组件类型见类内生成区
    from lectora.components.plugin.registry import PluginRegistry
    from lectora.components.security import TokenLike
else:
    # typeguard（type.mode=debug）会在运行期求值注解；这两个类型只在类型层
    # 存在（运行期导入 security / plugin 会与 Session 形成循环）。
    PluginRegistry = Any
    TokenLike = Any


def _empty_args() -> argparse.Namespace:
    return argparse.Namespace()

_log = get_logger("core.session")

_current: contextvars.ContextVar[Optional["Session"]] = \
    contextvars.ContextVar("session", default=None)

#: 进程级回退：请求线程看不到注入线程的 contextvar，靠这份拿到 Session。
_fallback: Optional["Session"] = None


# --------------------------------------------------------------------------- #
# 组件查找
# --------------------------------------------------------------------------- #


def _lookup(spec: marks.ComponentSpec, sess: "Session") -> Any:
    """首次访问建组件并登记收尾；收尾期间仍返回已建对象。"""
    sess._ensure_open()
    with sess._lock:
        built = sess._resources
        if spec.name in built:
            return built[spec.name]
        kwargs: dict[str, Any] = {}
        for index, pre in enumerate(spec.hooks.preinit):
            pre(sess, kwargs, marks.HookContext(
                stage="preinit", index=index, spec=spec))
        params = getattr(sess._params, spec.name, None) or {}
        cls = spec.cls
        assert cls is not None          # register 已校验
        component = cls(sess, params, **kwargs)
        value = component.value
        # 运行期对象在此统一拿到会话环境，业务类不必手写 self._session = …
        if isinstance(value, SessionBound):
            value.bind(sess)
        built[spec.name] = value
        sess._components[spec.name] = component
        for index, post in enumerate(spec.hooks.postinit):
            post(sess, component, marks.HookContext(
                stage="postinit", index=index, spec=spec))
        cleanup = getattr(component, "cleanup", None)
        if cleanup is not None:
            sess.register(spec.name, cleanup)
        return value


class Session:
    """进程环境：引导参数 + 惰性组件 + 收尾栈。

    ``boot`` / ``params`` 在构造时确定；组件由 ``@component`` 声明，首次访问
    才创建并登记收尾；``bootstrap=True`` 的组件在构造期立即创建。
    """

    # 由 tools/gen_session_stub.py 自动维护的注解。
    # >>> BEGIN >>>
    if TYPE_CHECKING:
        from ...components.catalog import FormatCatalog, SourceCatalog
        from ...components.cli import Cli
        from ...components.config.app import AppConfig
        from ...components.content.library import Library
        from ...components.module.registry import ModuleRegistry
        from ...components.paths.layout import Paths
        from ...components.pipeline.state import Pipeline
        from ...components.plugin.registry import PluginRegistry
        from ...components.plugin.view import PluginView
        from ...components.resource.uri import UriRegistry
        from ...components.security import SecurityManager
        from ...components.task.manager import TaskManager

    cli: "Cli"
    config: "AppConfig"
    formats: "FormatCatalog"
    library: "Library"
    modules: "ModuleRegistry"
    paths: "Paths"
    pipeline: "Pipeline"
    plugin_registry: "PluginRegistry"
    plugin_view: "PluginView"
    security: "SecurityManager"
    sources: "SourceCatalog"
    tasks: "TaskManager"
    uri_registry: "UriRegistry"

    @overload
    def maybe(self, name: Literal["cli"]) -> Optional["Cli"]: ...
    @overload
    def maybe(self, name: Literal["config"]) -> Optional["AppConfig"]: ...
    @overload
    def maybe(self, name: Literal["formats"]) -> Optional["FormatCatalog"]: ...
    @overload
    def maybe(self, name: Literal["library"]) -> Optional["Library"]: ...
    @overload
    def maybe(self, name: Literal["modules"]) -> Optional["ModuleRegistry"]: ...
    @overload
    def maybe(self, name: Literal["paths"]) -> Optional["Paths"]: ...
    @overload
    def maybe(self, name: Literal["pipeline"]) -> Optional["Pipeline"]: ...
    @overload
    def maybe(self, name: Literal["plugin_registry"]) -> Optional["PluginRegistry"]: ...
    @overload
    def maybe(self, name: Literal["plugin_view"]) -> Optional["PluginView"]: ...
    @overload
    def maybe(self, name: Literal["security"]) -> Optional["SecurityManager"]: ...
    @overload
    def maybe(self, name: Literal["sources"]) -> Optional["SourceCatalog"]: ...
    @overload
    def maybe(self, name: Literal["tasks"]) -> Optional["TaskManager"]: ...
    @overload
    def maybe(self, name: Literal["uri_registry"]) -> Optional["UriRegistry"]: ...
    # <<< END <<<

    def __init__(self, boot: Boot,
                 params: ComponentParams | None = None) -> None:
        self.boot: Boot = boot
        self._params: ComponentParams = (
            params if params is not None else ComponentParams())
        # args 由 parser 解析后注入：命令层直接 session.args.xxx，不给 Optional
        self.args: "argparse.Namespace" = _empty_args()
        self._lock: threading.RLock = threading.RLock()
        self._stack: list[tuple[str, Callable[[], None]]] = []
        self._closed: bool = False
        self._closing: bool = False
        #: 组件产出的对象（``session.<name>`` 的值）
        self._resources: dict[str, object] = {}
        #: 组件实例本身（``reload`` / 诊断用；不对外）
        self._components: dict[str, marks.ComponentLike] = {}

        # 入口已导入的组件在此装成惰性属性：本模块不导入任何 Component
        install(type(self))

        # 启动期必需的组件（如配置）在构造期就建好，生命周期归 Session
        for spec in marks._REGISTRY.values():
            if spec.bootstrap:
                getattr(self, spec.name)

    def set_args(self, args: argparse.Namespace) -> None:
        """注入 parser 解析结果（Session 先于 parser 建立）。"""
        self.args = args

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

    def maybe(self, name: str) -> Any:
        """按名字取组件；当前不可用（``enable_if`` 为假）→ ``None``。

        可选性用「访问失败」表达，调用方不必知道具体判据（例如插件是否
        启用属于 ``plugin`` 域的知识）。名字的精确返回类型由上方 ``overload``
        给出，实现只做一次转发。
        """
        try:
            return getattr(self, name)
        except SessionError:
            return None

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
        # 资源自己的 cleanup 已在收尾栈里执行；这里只丢引用并清缓存。
        with self._lock:
            self._resources.clear()
            self._components.clear()
            self._closing = False
            self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise SessionError("Session 已收尾：不能再创建运行期资源")

    # ------------------------------------------------------------------ #
    # 重载
    # ------------------------------------------------------------------ #

    def reload(self) -> None:
        """丢弃**已建**组件的缓存（不触发未建组件）。"""
        with self._lock:
            components = list(self._components.values())
        for component in components:
            fn = getattr(component, "reload", None)
            if fn is not None:
                fn()


# --------------------------------------------------------------------------- #
# 安装 / 读取
# --------------------------------------------------------------------------- #


def register(cls: type[object]) -> type[object]:
    """把 ``@marks.component`` 写好的 spec 注册为 Session 字段。

    name 为空或 spec 未绑定类都视为声明错误：条目不进注册表，``install``
    因此也不会给它挂属性。
    """
    spec = marks.spec_of(cls)
    if not spec.name:
        raise ValueError(
            f"组件 {cls.__name__} 缺少 @marks.component(name=...)：spec.name 为空")
    if spec.cls is None:
        raise ValueError(f"组件 {cls.__name__} 的 spec 未绑定类")
    marks._REGISTRY[spec.name] = spec
    return cls


def install(cls: type[object]) -> None:
    """把当前已注册的字段装成 ``cls`` 的惰性属性（幂等）。"""
    for spec in marks._REGISTRY.values():
        setattr(cls, spec.name, property(partial(_lookup, spec)))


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
    "register", "install", "install_session", "current", "maybe_current",
    "reset_session", "session_scope",
]
