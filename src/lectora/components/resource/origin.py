# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""origin 契约与 Session 级注册表。

origin 不是全局单例：每个 Session 一份，插件激活时登记、随 Session 结束丢弃。
一个 origin 拥有三件事：

- ``canonicalize``：把路径转成规范形式（纯函数，不读内容、不做 IO）；
- ``resolve``：鉴权后把 ``path + params`` 转成内容；
- ``authorize``：可选的额外鉴权，在默认 token 权限检查通过之后调用，只能拒绝。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional

from lectora.typecheck import FreeDict
from lectora.utils.identifier import BUILTIN_NAMESPACE

if TYPE_CHECKING:
    from lectora.components.security import TokenLike

RESOURCE_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")


def validate_resource_name(name: str, *, what: str) -> str:
    """origin / runner 名称：小写字母开头，仅字母、数字、``_``、``-``。"""
    raw = str(name or "").strip()
    if not RESOURCE_NAME_RE.fullmatch(raw):
        raise ValueError(f"{what} 名称非法：{name!r}")
    return raw


@dataclass(frozen=True)
class OriginRequest:
    """额外鉴权看到的规范化请求事实。"""

    uri: str
    runner: str
    origin_type: str
    path: str
    query: FreeDict
    token: Optional["TokenLike"]


class Origin:
    """插件注册 origin 时继承的基类。

    ``raw_path`` 为 ``False``（默认）时，``canonicalize``、额外鉴权与 ``resolve``
    看到的是**已解码**的路径，保证默认鉴权与 origin 语义同源；内置 origin 因
    历史路径语义自行解码，通过 ``raw_path=True`` 保留原路径。
    """

    raw_path: bool = False

    def canonicalize(self, path: str) -> str:
        """规范路径；默认原样返回。实现必须是纯函数。"""
        return path

    def resolve(self, path: str, params: FreeDict,
                token: Optional["TokenLike"]) -> Any:
        raise NotImplementedError

    def authorize(self, request: OriginRequest) -> Optional[str]:
        """额外鉴权：``None`` 放行，字符串为拒绝原因。"""
        return None


class FunctionOrigin(Origin):
    """把普通 ``(path, params, token)`` 解析函数包成 origin。"""

    def __init__(self, resolver: Callable[[str, FreeDict, Optional["TokenLike"]], Any],
                 *, canonicalize: Optional[Callable[[str], str]] = None,
                 authorize: Optional[Callable[[OriginRequest], Optional[str]]] = None,
                 raw_path: bool = False) -> None:
        self._resolver = resolver
        self._canonicalize = canonicalize
        self._authorize = authorize
        self.raw_path = raw_path

    def canonicalize(self, path: str) -> str:
        return self._canonicalize(path) if self._canonicalize else path

    def resolve(self, path: str, params: FreeDict,
                token: Optional["TokenLike"]) -> Any:
        return self._resolver(path, params, token)

    def authorize(self, request: OriginRequest) -> Optional[str]:
        return self._authorize(request) if self._authorize else None


class OriginRegistry:
    """当前 Session 的 origin 表；登记带归属，重复登记不静默覆盖。"""

    def __init__(self, origins: Optional[Mapping[str, Origin]] = None) -> None:
        self._origins: dict[str, Origin] = {}
        self._owners: dict[str, str] = {}
        for name, origin in (origins or {}).items():
            self.register(name, origin, owner=BUILTIN_NAMESPACE, replace=True)

    def register(self, name: str, origin: Origin, *, owner: str = "",
                 replace: bool = False) -> bool:
        """登记 origin；返回是否新增。同归属同对象视为幂等。"""
        key = validate_resource_name(name, what="origin")
        if not isinstance(origin, Origin):
            raise TypeError(f"origin {key} 必须是 Origin 实例")
        existing = self._origins.get(key)
        if existing is not None:
            if not replace:
                if self._owners.get(key) == owner and existing is origin:
                    return False
                raise ValueError(f"origin 已注册：{key}")
        self._origins[key] = origin
        self._owners[key] = owner
        return existing is None

    def unregister(self, name: str, *, owner: str = "") -> bool:
        key = str(name).lower()
        if key not in self._origins:
            return False
        if owner and self._owners.get(key) != owner:
            return False
        self._origins.pop(key, None)
        self._owners.pop(key, None)
        return True

    def get(self, name: str) -> Optional[Origin]:
        return self._origins.get(str(name).lower())

    def owner(self, name: str) -> str:
        return self._owners.get(str(name).lower(), "")

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._origins))

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name.lower() in self._origins

    def __len__(self) -> int:
        return len(self._origins)


__all__ = [
    "FunctionOrigin", "Origin", "OriginRegistry", "OriginRequest",
    "RESOURCE_NAME_RE", "validate_resource_name",
]
