# -*- coding: utf-8 -*-
"""Session 资源标记：装饰器、Protocol、注册表。

所有装饰器本质都是「在类上设置标记」，``field`` 装饰器执行时收集这些标记、
构建 :class:`FieldSpec` 并写入 :data:`_REGISTRY`。注册器（``_lookup``）与
存根生成器（``gen_session_stub.py``）从 :data:`_REGISTRY` 读取。

使用形式（在各子包的 Component 类上）::

    from lectora.core.session import marks

    @marks.field("security", "SecurityManager")
    @marks.stub_import(["from lectora.components.security import SecurityManager"])
    class SecurityComponent:
        ...

    @marks.field("library", "Library")
    @marks.acquire_token(PLACEHOLDER_PERMISSIONS)
    @marks.stub_import(["from lectora.components.content.library import Library"])
    class LibraryComponent:
        ...
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import (TYPE_CHECKING, Any, Callable, Iterable, Protocol, TypeVar,
                    runtime_checkable)

from lectora.typecheck import FreeDict

if TYPE_CHECKING:
    from lectora.components.security import TokenLike
    from .session import Session

    #: 类型层用真类型；运行期退回 ``Any`` —— typeguard（``type.mode=debug``）
    #: 会在装饰/调用时求值注解，而这两个类型只在类型层存在（运行期导入会
    #: 与 ``session`` / ``security`` 形成循环）。
    SessionLike = Session
    Tokenish = TokenLike
    #: 启用条件的精确形态：类型层能校验 guard 的入参。
    Guard = Callable[[Session], bool]
else:
    SessionLike = Any
    Tokenish = Any
    #: typeguard 会把含前向引用的 ``Callable[[X], bool]`` 退化成 0 个参数，
    #: 进而误判 guard 签名；运行期因此用 ``...`` 形态。
    Guard = Callable[..., bool]

# --------------------------------------------------------------------------- #
# 类型变量
# --------------------------------------------------------------------------- #

T_co = TypeVar("T_co", covariant=True)
_Cls = TypeVar("_Cls", bound=type[object])
"""被装饰的组件类：装饰器原样返回同一个类，类型因此保持不变。"""

# --------------------------------------------------------------------------- #
# 标记属性名（以下划线开头，避免与 Component 类自身属性冲突）
# --------------------------------------------------------------------------- #

_GUARD_ATTR = "_marks_guard"
_TOKEN_PERMS_ATTR = "_marks_token_permissions"
_STUB_IMPORTS_ATTR = "_marks_stub_imports"
_BOOTSTRAP_ATTR = "_marks_bootstrap"
_PARAMS_ATTR = "_marks_params"

# --------------------------------------------------------------------------- #
# 注册表
# --------------------------------------------------------------------------- #

_REGISTRY: dict[str, "FieldSpec"] = {}
_STUB_IMPORTS: set[str] = set()


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """一个运行期资源的声明（由 ``field`` 装饰器收集并注册）。

    - ``name``：属性名（``session.<name>``）；
    - ``cls``：Component 类本身；
    - ``py_type``：写进 ``Session`` 类型生成区的注解文本；
    - ``guard``：非 ``None`` 时，首次访问先检查 guard，返回 ``False`` 报
      :class:`~lectora.core.session.SessionError`；
    - ``token_permissions``：非 ``None`` 时，注册器实例化前用这些权限从
      ``session.security`` 派生令牌，以 ``token=`` 传入 ``__init__``；
    - ``bootstrap``：``True`` 时 Session 构造期立即构建（不等首次访问）；
    - ``params_type``：组件参数 dict 的 ``TypedDict`` 类型；存根生成器据此
      写 ``ComponentParams`` 的字段注解。
    """

    name: str
    cls: type[Any]                 # 组件的构造签名由各组件自己决定
    py_type: str
    guard: Guard | None = None
    token_permissions: tuple[str, ...] | None = None
    bootstrap: bool = False
    params_type: type[Any] | None = None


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
    注册器派生后以关键字参数注入。这里不引入 :class:`~typing.ParamSpec`：
    PEP 612 禁止在 ``P.args`` 之后再插入关键字参数，无法表达该形态。
    """

    def __call__(self, session: SessionLike, params: FreeDict,
                 *, token: Tokenish | None = None) -> T_co: ...


# --------------------------------------------------------------------------- #
# 装饰器
# --------------------------------------------------------------------------- #


def field(name: str, py_type: str = "Any") -> Callable[[_Cls], _Cls]:
    """注册一个 Component 类为 Session 的惰性属性。

    装饰时直接构建 :class:`FieldSpec` 并写入 :data:`_REGISTRY`。
    同时从类属性收集 ``stub_import`` 声明的绝对路径 import 行。

    ``name`` = 属性名（``session.<name>``）；
    ``py_type`` = 生成 pyi 用的注解文本。
    """

    def decorator(cls: _Cls) -> _Cls:
        spec = FieldSpec(
            name=name,
            cls=cls,
            py_type=py_type,
            guard=getattr(cls, _GUARD_ATTR, None),
            token_permissions=getattr(cls, _TOKEN_PERMS_ATTR, None),
            bootstrap=bool(getattr(cls, _BOOTSTRAP_ATTR, False)),
            params_type=getattr(cls, _PARAMS_ATTR, None),
        )
        _REGISTRY[name] = spec
        imports = getattr(cls, _STUB_IMPORTS_ATTR, ())
        _STUB_IMPORTS.update(imports)
        return cls

    return decorator


def enable_if(guard: Guard) -> Callable[[_Cls], _Cls]:
    """声明资源的启用条件。

    ``guard`` 返回 ``False`` 时，首次访问报
    :class:`~lectora.core.session.SessionError`（不创建实例）。
    """

    def decorator(cls: _Cls) -> _Cls:
        setattr(cls, _GUARD_ATTR, guard)
        return cls

    return decorator


def acquire_token(permissions: Iterable[str]) -> Callable[[_Cls], _Cls]:
    """声明资源需要持有这些权限的令牌。

    注册器实例化时从 ``session.security`` 派生令牌：
    ``sec.derive(root_token, permissions)``，以 ``token=`` 命名参数传入
    Component ``__init__``。

    隐含依赖：声明了 ``acquire_token`` 的资源要求 ``security`` 已就绪
    （惰性加载天然保证：访问 ``session.security`` 先于派生令牌）。
    """

    perms = tuple(permissions)

    def decorator(cls: _Cls) -> _Cls:
        setattr(cls, _TOKEN_PERMS_ATTR, perms)
        return cls

    return decorator


def bootstrap(cls: _Cls) -> _Cls:
    """声明组件在 Session 构造期立即构建（不等首次访问）。

    与 ``field`` / ``acquire_token`` 一样通过类属性传递，必须写在
    ``@field`` **之下**（``field`` 装饰时才读取）。
    """
    setattr(cls, _BOOTSTRAP_ATTR, True)
    return cls


def params(spec: type[object]) -> Callable[[_Cls], _Cls]:
    """声明组件构造参数的 ``TypedDict`` 类型。

    ``Session._lookup`` 传入的仍是 dict；``spec`` 只用于存根生成器写
    ``ComponentParams`` 的字段注解。同样必须写在 ``@field`` 之下。
    """

    def decorator(cls: _Cls) -> _Cls:
        setattr(cls, _PARAMS_ATTR, spec)
        return cls

    return decorator


def stub_import(imports: list[str]) -> Callable[[_Cls], _Cls]:
    """声明存根 import 行（绝对路径）。

    声明时写绝对路径（如 ``from lectora.components.content.library import Library``），
    存根生成器负责转换为 pyi 所在位置的相对路径。
    ``field`` 装饰器执行时从类属性收集这些声明。
    """

    def decorator(cls: _Cls) -> _Cls:
        setattr(cls, _STUB_IMPORTS_ATTR, tuple(imports))
        return cls

    return decorator


# --------------------------------------------------------------------------- #
# 读取
# --------------------------------------------------------------------------- #


def collected_stub_imports() -> list[str]:
    """返回排序去重后的存根 import 行（绝对路径）。"""
    return sorted(_STUB_IMPORTS)


__all__ = [
    "FieldSpec", "ComponentLike", "TokenInit",
    "field", "enable_if", "acquire_token", "bootstrap", "params", "stub_import",
    "collected_stub_imports",
    "_REGISTRY", "_STUB_IMPORTS",
]
