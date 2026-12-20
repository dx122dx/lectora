# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Session：进程级唯一入口（组件注册表 + 懒加载 + LIFO 收尾）。

``boot`` 在构造时确定；组件由 :mod:`.marks` 声明、经
:meth:`Session.register` **显式注册**（组件模块导入本身不产生注册副作用），
首次获取才创建并登记收尾，``close()`` 逆序执行。``bootstrap=True`` 的组件
在注册时立即创建，因此只读命令也只碰配置这类必需资源，不会建 VFS。
组件自己的构造参数在组件内声明为 ``Params``，仅随下标注册传入；
调用形式 ``session.register(C1, ...)`` 不接受参数。

获取与注册统一为「调用式返回 tuple / 下标式返回单值」：

- ``session.register(C1, C2)`` / ``session.register[C](Params(...))`` /
  ``session.register[C]()``
- ``session.get(C1, C2)`` / ``session.get[C]()`` —— 产出对象（value）
- ``session.get_component(C1, C2)`` / ``session.get_component[C]()`` —— 组件实例
- ``session.maybe(...)`` / ``session.maybe[C]()`` —— 获取失败返回 ``None``
- ``session.maybe_component(...)`` / ``session.maybe_component[C]()``

组件按类作键查找，类型由 ``marks.Component[T]`` 泛型参数静态推导，无需生成存根。

安装语义沿用 ``contextvar + 进程级回退``：``ThreadingHTTPServer`` 的请求
线程不继承 contextvar，靠 ``_fallback`` 取到同一个 Session。
"""
from __future__ import annotations

import contextvars
import threading
from collections.abc import Mapping
from contextlib import contextmanager
from typing import (TYPE_CHECKING, Any, Callable, Generator, Literal, Optional,
                    TypeVar, cast, overload)

from typing_extensions import TypeVarTuple, Unpack

from lectora.utils.console import get_logger

from ..bootstrap import Boot
from . import marks
from .bound import SessionBound, SessionError

if TYPE_CHECKING:  # 仅类型：模块内签名自用，组件类型见各 Component
    from lectora.components.plugin.registry import PluginRegistry
    from lectora.components.security import TokenLike
else:
    # agent 装的内检查会在运行期求值注解；这两个类型只在类型层存在
    # （运行期导入 security / plugin 会与 Session 形成循环）。
    PluginRegistry = Any
    TokenLike = Any


_log = get_logger("core.session")

_current: contextvars.ContextVar[Optional["Session"]] = \
    contextvars.ContextVar("session", default=None)

#: 进程级回退：请求线程看不到注入线程的 contextvar，靠这份拿到 Session。
_fallback: Optional["Session"] = None


_T = TypeVar("_T")
_T1 = TypeVar("_T1")
_T2 = TypeVar("_T2")
_T3 = TypeVar("_T3")
_T4 = TypeVar("_T4")
_Ts = TypeVarTuple("_Ts")


# --------------------------------------------------------------------------- #
# 访问 / 注册代理
# --------------------------------------------------------------------------- #
class _Proxy:
    """组件操作代理基类：实例绑定到所属 Session。"""

    __slots__ = ("_session",)

    def __init__(self, session: "Session") -> None:
        self._session = session


class _GetProxy(_Proxy):
    """``session.get(C1, ...)`` → tuple[value, ...]；``session.get[C]()`` → value。"""

    @overload
    def __call__(self, c: type[marks.Component[_T]], /) -> tuple[_T]: ...
    @overload
    def __call__(self, c1: type[marks.Component[_T1]],
                 c2: type[marks.Component[_T2]], /) -> tuple[_T1, _T2]: ...
    @overload
    def __call__(self, c1: type[marks.Component[_T1]],
                 c2: type[marks.Component[_T2]],
                 c3: type[marks.Component[_T3]], /) \
            -> tuple[_T1, _T2, _T3]: ...
    @overload
    def __call__(self, c1: type[marks.Component[_T1]],
                 c2: type[marks.Component[_T2]],
                 c3: type[marks.Component[_T3]],
                 c4: type[marks.Component[_T4]], /) \
            -> tuple[_T1, _T2, _T3, _T4]: ...
    @overload
    def __call__(self, *components: type[marks.Component[Any]]) \
            -> tuple[Any, ...]: ...

    def __call__(self, *components: type[marks.Component[Any]]) \
            -> tuple[Any, ...]:
        return tuple(self._session._component_value(cls) for cls in components)

    def __getitem__(self, component: type[marks.Component[_T]]) \
            -> Callable[[], _T]:
        def get_one() -> _T:
            return cast(_T, self._session._component_value(component))

        return get_one


class _GetComponentProxy(_Proxy):
    """``get_component(C1, ...)`` → tuple[组件, ...]；``get_component[C]()`` → 组件。"""

    @overload
    def __call__(self, c: type[_T], /) -> tuple[_T]: ...
    @overload
    def __call__(self, c1: type[_T1], c2: type[_T2], /) \
            -> tuple[_T1, _T2]: ...
    @overload
    def __call__(self, c1: type[_T1], c2: type[_T2], c3: type[_T3], /) \
            -> tuple[_T1, _T2, _T3]: ...
    @overload
    def __call__(self, c1: type[_T1], c2: type[_T2], c3: type[_T3],
                 c4: type[_T4], /) -> tuple[_T1, _T2, _T3, _T4]: ...
    @overload
    def __call__(self, *components: type[Any]) -> tuple[Any, ...]: ...

    def __call__(self, *components: type[Any]) -> tuple[Any, ...]:
        return tuple(self._session._component(cls) for cls in components)

    def __getitem__(self, component: type[_T]) -> Callable[[], _T]:
        def get_one() -> _T:
            return cast(_T, self._session._component(component))

        return get_one


class _MaybeProxy(_Proxy):
    """``maybe(...)`` / ``maybe[C]()``：获取失败（未注册 / 未启用）→ ``None``。"""

    @overload
    def __call__(self, c: type[marks.Component[_T]], /) \
            -> tuple[Optional[_T]]: ...
    @overload
    def __call__(self, c1: type[marks.Component[_T1]],
                 c2: type[marks.Component[_T2]], /) \
            -> tuple[Optional[_T1], Optional[_T2]]: ...
    @overload
    def __call__(self, c1: type[marks.Component[_T1]],
                 c2: type[marks.Component[_T2]],
                 c3: type[marks.Component[_T3]], /) \
            -> tuple[Optional[_T1], Optional[_T2], Optional[_T3]]: ...
    @overload
    def __call__(self, *components: type[marks.Component[Any]]) \
            -> tuple[Any, ...]: ...

    def __call__(self, *components: type[marks.Component[Any]]) \
            -> tuple[Any, ...]:
        return tuple(self._session._maybe_value(cls) for cls in components)

    def __getitem__(self, component: type[marks.Component[_T]]) \
            -> Callable[[], Optional[_T]]:
        def maybe_one() -> Optional[_T]:
            return cast(Optional[_T], self._session._maybe_value(component))

        return maybe_one


class _MaybeComponentProxy(_Proxy):
    """``maybe_component(...)`` / ``maybe_component[C]()``：失败 → ``None``。"""

    @overload
    def __call__(self, c: type[_T], /) -> tuple[Optional[_T]]: ...
    @overload
    def __call__(self, c1: type[_T1], c2: type[_T2], /) \
            -> tuple[Optional[_T1], Optional[_T2]]: ...
    @overload
    def __call__(self, c1: type[_T1], c2: type[_T2], c3: type[_T3], /) \
            -> tuple[Optional[_T1], Optional[_T2], Optional[_T3]]: ...
    @overload
    def __call__(self, *components: type[Any]) \
            -> tuple[Any, ...]: ...

    def __call__(self, *components: type[Any]) -> tuple[Any, ...]:
        return tuple(self._session._maybe_component(cls) for cls in components)

    def __getitem__(self, component: type[_T]) \
            -> Callable[[], Optional[_T]]:
        def maybe_one() -> Optional[_T]:
            return cast(Optional[_T],
                        self._session._maybe_component(component))

        return maybe_one


class _RegisterTarget:
    """``session.register[C](Params(...))`` / ``session.register[C]()``。

    只有下标单组件形式允许携带该组件自己的 Params；调用形式
    ``session.register(C1, ...)`` 不接受参数。
    """

    __slots__ = ("_session", "_component")

    def __init__(self, session: "Session",
                 component: type[marks.Component[Any]]) -> None:
        self._session = session
        self._component = component

    def __call__(self, params: Mapping[str, Any] | None = None) -> bool:
        if params is not None and not isinstance(params, Mapping):
            raise TypeError(
                f"{getattr(self._component, '__name__', self._component)} "
                f"的 Params 必须是 Mapping，得到 {type(params).__name__}")
        return self._session._register_component(self._component, params)


class _RegisterProxy(_Proxy):
    """``session.register(C1, ...)`` → tuple[bool, ...]；``register[C](...)`` → bool。"""

    def __call__(self, *components: type[marks.Component[Any]]) \
            -> tuple[bool, ...]:
        return tuple(self._session._register_component(cls) for cls in components)

    def __getitem__(self, component: type[marks.Component[Any]]) \
            -> _RegisterTarget:
        return _RegisterTarget(self._session, component)


# --------------------------------------------------------------------------- #
# Session
# --------------------------------------------------------------------------- #
class Session:
    """进程环境：引导参数 + 组件注册表 + 惰性构造 + 收尾栈。

    ``boot`` 在构造时确定；注册与获取经实例上的代理完成
    （``register`` / ``get`` / ``get_component`` / ``maybe`` /
    ``maybe_component``）。``bootstrap=True`` 的组件在注册时立即创建。
    """

    get: _GetProxy
    get_component: _GetComponentProxy
    maybe: _MaybeProxy
    maybe_component: _MaybeComponentProxy
    register: _RegisterProxy

    def __init__(self, boot: Boot) -> None:
        self.boot: Boot = boot
        self._params: dict[type[Any], Mapping[str, Any]] = {}
        self._lock: threading.RLock = threading.RLock()
        self._stack: list[tuple[str, Callable[[], None]]] = []
        self._closed: bool = False
        self._closing: bool = False
        #: 已注册组件的声明（按组件类索引）
        self._registry: dict[type[Any], marks.ComponentSpec] = {}
        #: 组件产出的对象（``session.get(C)`` 的值）
        self._resources: dict[type[Any], object] = {}
        #: 组件实例本身（``get_component`` / ``reload`` / 诊断用）
        self._components: dict[type[Any], marks.Component[Any]] = {}

        self.get = _GetProxy(self)
        self.get_component = _GetComponentProxy(self)
        self.maybe = _MaybeProxy(self)
        self.maybe_component = _MaybeComponentProxy(self)
        self.register = _RegisterProxy(self)

    @classmethod
    def current(cls) -> "Session":
        """当前 Session；未安装 → ``SessionError``。"""
        return current()

    @classmethod
    def maybe_current(cls) -> Optional["Session"]:
        return maybe_current()

    # ------------------------------------------------------------------ #
    # 注册
    # ------------------------------------------------------------------ #

    def _register_component(self, cls: type[Any],
                            params: Mapping[str, Any] | None = None) -> bool:
        """登记一个组件类；已登记 → ``False``（不重复执行钩子）。"""
        self._ensure_open()
        if not (isinstance(cls, type)
                and issubclass(cls, marks.Component)):
            raise TypeError(f"{cls!r} 不是 Component 子类")
        with self._lock:
            if cls in self._registry:
                return False
            spec = marks.spec_of(cls)
            self._registry[cls] = spec
            if params is not None:
                self._params[cls] = params
        try:
            for post in spec.hooks.postregister:
                post(self)
        except Exception:
            with self._lock:
                self._registry.pop(cls, None)
                self._params.pop(cls, None)
            raise
        if spec.bootstrap:
            self._component(cls)
        return True

    # ------------------------------------------------------------------ #
    # 获取
    # ------------------------------------------------------------------ #

    def _component(self, cls: type[Any]) -> marks.Component[Any]:
        """按组件类取组件实例；首次访问才构造并登记收尾。"""
        self._ensure_open()
        with self._lock:
            built = self._components.get(cls)
            if built is not None:
                return built
            spec = self._registry.get(cls)
            if spec is None:
                raise SessionError(
                    f"组件 {getattr(cls, '__name__', cls)} 未注册")
            kwargs: dict[str, Any] = {}
            for index, pre in enumerate(spec.hooks.preinit):
                pre(self, kwargs, marks.HookContext(
                    stage="preinit", index=index, spec=spec))
            params = self._params.get(cls, {})
            component_cls = spec.cls if spec.cls is not None else cls
            component = component_cls(self, params, **kwargs)
            value = component.value
            # 运行期对象在此统一拿到会话环境，业务类不必手写 self._session = …
            if isinstance(value, SessionBound):
                value.bind(self)
            self._resources[cls] = value
            self._components[cls] = component
            for index, post in enumerate(spec.hooks.postinit):
                post(self, component, marks.HookContext(
                    stage="postinit", index=index, spec=spec))
            cleanup = getattr(component, "cleanup", None)
            if cleanup is not None:
                self.add_cleanup(getattr(cls, "__name__", str(cls)), cleanup)
            return component

    def _component_value(self, cls: type[Any]) -> Any:
        self._ensure_open()
        with self._lock:
            if cls in self._resources:
                return self._resources[cls]
        return self._component(cls).value

    def _maybe_component(self, cls: type[Any]) -> Any:
        try:
            return self._component(cls)
        except SessionError:
            return None

    def _maybe_value(self, cls: type[Any]) -> Any:
        try:
            return self._component_value(cls)
        except SessionError:
            return None

    # ------------------------------------------------------------------ #
    # 收尾栈
    # ------------------------------------------------------------------ #

    def add_cleanup(self, name: str, close: Callable[[], None]) -> None:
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
        ``_closed`` 并清字段，此后获取一律 ``SessionError``。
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

    ``global_fallback=True`` 同时写进程级回退（CLI 用：HTTP 请求线程不
    继承 contextvar）；默认只切本线程作用域（测试 / 子流程）。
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
    "install_session", "current", "maybe_current",
    "reset_session", "session_scope",
]
