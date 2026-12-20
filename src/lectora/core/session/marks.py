# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Session 组件声明：泛型 Component、spec、装饰器与 hooks。

组件类继承 :class:`Component` 声明产出类型；装饰器把声明写进类属性
``_session_component_spec``（spec 缺失时自建），注册由
:meth:`lectora.core.session.session.Session.register` 在显式调用时写入
Session 实例的注册表 —— 导入组件模块本身不产生注册副作用。

- :func:`component` 设置 name / bootstrap / hooks；
- :func:`enable_if` 声明启用条件（preinit），为假时访问抛 SessionError；
- :func:`dependencies` 声明依赖组件（postregister），注册本组件时自动拉起；
- :func:`hook` 是调整 hooks 的唯一入口。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import (TYPE_CHECKING, Any, Callable, Generic, Literal, Protocol,
                    Sequence, TypeVar, cast)

from lectora.typecheck import FreeDict
from .bound import SessionError

if TYPE_CHECKING:
    from lectora.components.security import TokenLike
    from .session import Session

    #: 类型层用真类型；运行期退回 ``Any`` —— agent 装的内检查会在调用时求值
    #: 注解，而这些类型只在类型层存在（运行期导入会与 ``session`` /
    #: ``security`` 形成循环）。
    SessionLike = Session
    Tokenish = TokenLike
    Guard = Callable[[Session], bool]
    PreInit = Callable[[Session, dict[str, Any], "HookContext"], None]
    PostInit = Callable[[Session, "Component[Any]", "HookContext"], None]
    PostRegister = Callable[[Session], None]
    HookFn = Callable[["Hooks"], "Hooks"]
else:
    SessionLike = Any
    Tokenish = Any
    #: typeguard 会把含前向引用的 ``Callable[[X], bool]`` 退化成 0 个参数，
    #: 进而误判 guard 签名；运行期因此用 ``...`` 形态。
    Guard = Callable[..., bool]
    PreInit = Callable[..., None]
    PostInit = Callable[..., None]
    PostRegister = Callable[..., None]
    HookFn = Callable[..., Any]

# --------------------------------------------------------------------------- #
# 类型变量
# --------------------------------------------------------------------------- #

T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)
_Cls = TypeVar("_Cls")
"""被装饰的组件类：装饰器原样返回同一个类，类型因此保持不变。"""

#: 组件声明所在类属性名（spec 的唯一存放点）。
SPEC_ATTR = "_session_component_spec"


class Component(Generic[T]):
    """Session 组件基类：``value`` 的类型即组件的产出类型 ``T``。

    组件实例与产出对象都由 Session 持有；子类在 ``__init__`` 里赋值 ``value``。
    泛型参数让 ``session.get(ComponentType)`` 无需存根即可静态推导产出类型。
    """

    value: T


# --------------------------------------------------------------------------- #
# spec
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Hooks:
    """组件的生命周期钩子。

    - ``preinit``：构造组件前执行，第二参数是会以 ``**kwargs`` 传给
      ``__init__`` 的 dict（如 ``token``）；抛异常即拒绝加载。
    - ``postinit``：收到组件实例，在 value 产出后执行。
    - ``postregister``：组件登记进注册表后执行，收到 Session；用于注册期
      副作用（如 ``dependencies`` 拉起依赖）。
    """

    preinit: Sequence[PreInit] = ()
    postinit: Sequence[PostInit] = ()
    postregister: Sequence[PostRegister] = ()


@dataclass(frozen=True, slots=True)
class ComponentSpec:
    """一个运行期组件的声明（由装饰器写入 ``cls._session_component_spec``）。

    - ``name``：诊断 / 令牌命名用，可为空；
    - ``cls``：Component 类本身；
    - ``bootstrap``：``True`` 时注册即构建（不等首次访问）；
    - ``hooks``：生命周期钩子。
    """

    name: str = ""
    cls: type[Any] | None = None
    bootstrap: bool = False
    hooks: Hooks = Hooks()


@dataclass(frozen=True, slots=True)
class HookContext:
    """一次 hook 调用的上下文。

    ``stage`` / ``index`` 描述它在哪个阶段、该阶段内的第几个执行；
    ``spec`` 是所属组件的完整声明（``name`` 等据此取值，不必在 Session
    上存「正在构建谁」这类隐式状态）。
    """

    stage: Literal["preinit", "postinit"]
    index: int
    spec: ComponentSpec


def _label(spec: ComponentSpec) -> str:
    if spec.name:
        return spec.name
    if spec.cls is not None:
        return spec.cls.__name__
    return "<component>"


# --------------------------------------------------------------------------- #
# 注册表
# --------------------------------------------------------------------------- #


def spec_of(cls: object) -> ComponentSpec:
    """取（必要时自建）类上的 spec；不写注册表。"""
    target = cast(type[Any], cls)
    spec = getattr(target, SPEC_ATTR, None)
    if spec is None:
        spec = ComponentSpec(cls=target)
        setattr(target, SPEC_ATTR, spec)
    elif spec.cls is None:
        spec = replace(spec, cls=target)
        setattr(target, SPEC_ATTR, spec)
    return spec


# --------------------------------------------------------------------------- #
# Protocol
# --------------------------------------------------------------------------- #


class TokenInit(Protocol[T_co]):
    """函数级别 Protocol：组件 ``__init__`` 的统一签名。

    ``params`` 是 Session 构造时按组件类传入的参数字典；``token`` 由
    preinit hook 注入后以关键字参数传入。这里不引入
    :class:`~typing.ParamSpec`：PEP 612 禁止在 ``P.args`` 之后再插入关键字
    参数，无法表达该形态。
    """

    def __call__(self, session: SessionLike, params: FreeDict,
                 *, token: Tokenish | None = None) -> T_co: ...


# --------------------------------------------------------------------------- #
# 装饰器
# --------------------------------------------------------------------------- #


def hook(fn: HookFn) -> Callable[[_Cls], _Cls]:
    """用 ``fn`` 调整组件的 :class:`Hooks`。

    ``fn`` 收到当前 hooks 并返回新的 hooks；这是注入 hook 的唯一入口，
    ``enable_if``、``dependencies`` 与 ``security.component.acquire_token`` 都走这里。
    """

    def decorator(cls: _Cls) -> _Cls:
        spec = spec_of(cls)
        setattr(cls, SPEC_ATTR, replace(spec, hooks=fn(spec.hooks)))
        return cls

    return decorator


def component(name: str = "", *,
              bootstrap: bool = False,
              hooks: Hooks | None = None) -> Callable[[_Cls], _Cls]:
    """声明组件：诊断名、是否 bootstrap、额外 hooks。

    ``hooks`` 追加在已有 hooks 之后（``enable_if`` 等先执行），最终由
    :meth:`Session.register` 在显式调用时读取。
    """

    def decorator(cls: _Cls) -> _Cls:
        spec = spec_of(cls)
        merged = spec.hooks
        if hooks is not None:
            merged = Hooks(
                preinit=tuple(spec.hooks.preinit) + tuple(hooks.preinit),
                postinit=tuple(spec.hooks.postinit) + tuple(hooks.postinit),
                postregister=(tuple(spec.hooks.postregister)
                              + tuple(hooks.postregister)),
            )
        setattr(cls, SPEC_ATTR, replace(
            spec,
            name=name,
            cls=cls,
            bootstrap=bootstrap,
            hooks=merged,
        ))
        return cls

    return decorator


def enable_if(guard: Guard) -> Callable[[_Cls], _Cls]:
    """声明组件的启用条件。

    ``guard`` 返回 ``False`` 时，首次获取经 preinit 报
    :class:`~lectora.core.session.SessionError`（不创建实例）。
    """

    def decorator(cls: _Cls) -> _Cls:
        def preinit(session: SessionLike, kwargs: dict[str, Any],
                    ctx: HookContext) -> None:
            if not guard(session):
                raise SessionError(
                    f"资源 {_label(ctx.spec)} 当前未启用（enable_if 为假）")

        return hook(lambda hooks: replace(
            hooks, preinit=tuple(hooks.preinit) + (preinit,)))(cls)

    return decorator


def dependencies(*components: type[Component[Any]]) -> Callable[[_Cls], _Cls]:
    """声明依赖组件：本组件登记后自动把依赖拉进同一 Session 注册表。

    仅作为拉起入口，不做拓扑排序 —— 构造顺序仍由首次获取的惰性访问决定。
    通过 ``postregister`` hook 注入：此时本组件已写入注册表，循环依赖在
    重入 ``register`` 时因已登记而自然终止。
    """
    deps = tuple(components)

    def postregister(session: SessionLike) -> None:
        session.register(*deps)

    return hook(lambda hooks: replace(
        hooks,
        postregister=tuple(hooks.postregister) + (postregister,)))


__all__ = [
    "Component", "ComponentSpec", "Hooks", "HookContext", "TokenInit",
    "hook", "component", "enable_if", "dependencies", "spec_of",
    "SPEC_ATTR",
]
