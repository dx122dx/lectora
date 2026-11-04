# -*- coding: utf-8 -*-
"""Session 组件声明：spec、装饰器与注册表。

组件类由一组装饰器声明，声明结果统一写在类属性 ``_session_component_spec``：

- :func:`component` 补全 name / py_type / bootstrap；
- :func:`params` / :func:`stub_import` 填 ``stub_spec``（存根生成用）；
- :func:`hook` 调整 ``hooks``，:func:`enable_if` 与 ``security.acquire_token``
  都经它注入 preinit。

三个标记装饰器必须写在 ``@component`` 之下（先执行）：spec 缺失时它们自建，
``component`` 最后用 ``dataclasses.replace`` 补全。注册由
:func:`lectora.core.session.register` 负责，它把类属性里的 spec 写进
:data:`_REGISTRY`。

使用形式::

    from lectora.core.session import marks, register

    @register
    @marks.component("security", "SecurityManager")
    @marks.stub_import(["from lectora.components.security import SecurityManager"])
    class SecurityComponent:
        ...
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import (TYPE_CHECKING, Any, Callable, Iterable, Literal, Protocol,
                    Sequence, TypeVar, runtime_checkable)

from lectora.typecheck import FreeDict
from .bound import SessionError

if TYPE_CHECKING:
    from lectora.components.security import TokenLike
    from .session import Session

    #: 类型层用真类型；运行期退回 ``Any`` —— typeguard（``type.mode=debug``）
    #: 会在调用时求值注解，而这些类型只在类型层存在（运行期导入会与
    #: ``session`` / ``security`` 形成循环）。
    SessionLike = Session
    Tokenish = TokenLike
    Guard = Callable[[Session], bool]
    PreInit = Callable[[Session, dict[str, Any], "HookContext"], None]
    PostInit = Callable[[Session, "ComponentLike", "HookContext"], None]
    HookFn = Callable[["Hooks"], "Hooks"]
else:
    SessionLike = Any
    Tokenish = Any
    #: typeguard 会把含前向引用的 ``Callable[[X], bool]`` 退化成 0 个参数，
    #: 进而误判 guard 签名；运行期因此用 ``...`` 形态。
    Guard = Callable[..., bool]
    PreInit = Callable[..., None]
    PostInit = Callable[..., None]
    HookFn = Callable[..., Any]

# --------------------------------------------------------------------------- #
# 类型变量
# --------------------------------------------------------------------------- #

T_co = TypeVar("T_co", covariant=True)
_Cls = TypeVar("_Cls", bound=type[object])
"""被装饰的组件类：装饰器原样返回同一个类，类型因此保持不变。"""

#: 组件声明所在类属性名（spec 的唯一存放点）。
SPEC_ATTR = "_session_component_spec"

# --------------------------------------------------------------------------- #
# spec
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class StubSpec:
    """类型存根生成所需的信息。

    - ``py_type``：写进 ``Session`` 类型生成区的注解文本（可与类名不同，
      如 ``ConfigComponent`` → ``AppConfig``）；
    - ``params_type``：组件参数 dict 的 ``TypedDict``，存根生成器据此写
      ``ComponentParams`` 的字段注解；
    - ``imports``：写进 ``Session`` 类型生成区的绝对 import 行。
    """

    py_type: str = "Any"
    params_type: type[Any] | None = None
    imports: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Hooks:
    """组件的初始化钩子。

    ``preinit`` 在构造组件前执行，第二参数是会以 ``**kwargs`` 传给
    ``__init__`` 的 dict（如 ``token``）；抛异常即拒绝加载。
    ``postinit`` 收到组件实例，在 value 产出后执行。
    """

    preinit: Sequence[PreInit] = ()
    postinit: Sequence[PostInit] = ()


@dataclass(frozen=True, slots=True)
class ComponentSpec:
    """一个运行期组件的声明（由装饰器写入 ``cls._session_component_spec``）。

    - ``name``：属性名（``session.<name>``）；
    - ``cls``：Component 类本身；
    - ``bootstrap``：``True`` 时 Session 构造期立即构建（不等首次访问）；
    - ``stub_spec``：存根生成信息；
    - ``hooks``：初始化钩子。
    """

    name: str = ""
    cls: type[Any] | None = None
    bootstrap: bool = False
    stub_spec: StubSpec = StubSpec()
    hooks: Hooks = Hooks()


@dataclass(frozen=True, slots=True)
class HookContext:
    """一次 hook 调用的上下文。

    ``stage`` / ``index`` 描述它在哪个阶段、该阶段内的第几个执行；
    ``spec`` 是所属组件的完整声明（``name`` 等据此取值，不必在 Session
    上存"正在构建谁"这类隐式状态）。
    """

    stage: Literal["preinit", "postinit"]
    index: int
    spec: ComponentSpec


# --------------------------------------------------------------------------- #
# 注册表
# --------------------------------------------------------------------------- #

_REGISTRY: dict[str, ComponentSpec] = {}


def spec_of(cls: type[object]) -> ComponentSpec:
    """取（必要时自建）类上的 spec；不写注册表。"""
    spec = getattr(cls, SPEC_ATTR, None)
    if spec is None:
        spec = ComponentSpec(cls=cls)
        setattr(cls, SPEC_ATTR, spec)
    return spec


# --------------------------------------------------------------------------- #
# Protocol
# --------------------------------------------------------------------------- #


@runtime_checkable
class ComponentLike(Protocol):
    """类级别 Protocol：约束 Component 的契约。

    每个 Component 必须有 ``value`` 属性（惰性加载的实际对象）；
    ``cleanup`` / ``reload`` 可选——有则被注册器调用。
    """

    @property
    def value(self) -> Any: ...


class TokenInit(Protocol[T_co]):
    """函数级别 Protocol：组件 ``__init__`` 的统一签名。

    ``params`` 是 ``ComponentParams`` 中与字段名对应的 dict；``token`` 由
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
    ``enable_if`` 与 ``security.acquire_token`` 都走这里。
    """

    def decorator(cls: _Cls) -> _Cls:
        spec = spec_of(cls)
        setattr(cls, SPEC_ATTR, replace(spec, hooks=fn(spec.hooks)))
        return cls

    return decorator


def component(name: str, py_type: str = "Any", *,
              bootstrap: bool = False,
              hooks: Hooks | None = None) -> Callable[[_Cls], _Cls]:
    """声明组件：属性名、存根类型、是否 bootstrap、额外 hooks。

    ``hooks`` 追加在已有 hooks 之后（``enable_if`` 等先执行），最终仍由
    :func:`lectora.core.session.register` 写入注册表。
    """

    def decorator(cls: _Cls) -> _Cls:
        spec = spec_of(cls)
        merged = spec.hooks
        if hooks is not None:
            merged = Hooks(
                preinit=tuple(spec.hooks.preinit) + tuple(hooks.preinit),
                postinit=tuple(spec.hooks.postinit) + tuple(hooks.postinit),
            )
        setattr(cls, SPEC_ATTR, replace(
            spec,
            name=name,
            cls=cls,
            bootstrap=bootstrap,
            stub_spec=replace(spec.stub_spec, py_type=py_type),
            hooks=merged,
        ))
        return cls

    return decorator


def enable_if(guard: Guard) -> Callable[[_Cls], _Cls]:
    """声明组件的启用条件。

    ``guard`` 返回 ``False`` 时，首次访问经 preinit 报
    :class:`~lectora.core.session.SessionError`（不创建实例）。
    """

    def decorator(cls: _Cls) -> _Cls:
        def preinit(session: SessionLike, kwargs: dict[str, Any],
                    ctx: HookContext) -> None:
            if not guard(session):
                raise SessionError(f"资源 {ctx.spec.name} 当前未启用（enable_if 为假）")

        return hook(lambda hooks: replace(
            hooks, preinit=tuple(hooks.preinit) + (preinit,)))(cls)

    return decorator


def params(spec_type: type[object]) -> Callable[[_Cls], _Cls]:
    """声明组件构造参数的 ``TypedDict`` 类型（存根生成用）。"""

    def decorator(cls: _Cls) -> _Cls:
        spec = spec_of(cls)
        setattr(cls, SPEC_ATTR, replace(
            spec, stub_spec=replace(spec.stub_spec, params_type=spec_type)))
        return cls

    return decorator


def stub_import(imports: Iterable[str]) -> Callable[[_Cls], _Cls]:
    """声明存根 import 行（绝对路径）。

    声明时写绝对路径（如 ``from lectora.components.content.library import Library``），
    存根生成器负责转换为 pyi 所在位置的相对路径。
    """

    def decorator(cls: _Cls) -> _Cls:
        spec = spec_of(cls)
        setattr(cls, SPEC_ATTR, replace(
            spec, stub_spec=replace(spec.stub_spec,
                                    imports=tuple(imports))))
        return cls

    return decorator


# --------------------------------------------------------------------------- #
# 读取
# --------------------------------------------------------------------------- #


def collected_stub_imports() -> list[str]:
    """返回排序去重后的存根 import 行（绝对路径）。"""
    return sorted({line for spec in _REGISTRY.values()
                   for line in spec.stub_spec.imports})


__all__ = [
    "ComponentSpec", "StubSpec", "Hooks", "HookContext", "ComponentLike",
    "TokenInit", "hook", "component", "params", "stub_import", "enable_if",
    "spec_of", "collected_stub_imports",
    "SPEC_ATTR", "_REGISTRY",
]
