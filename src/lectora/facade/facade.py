# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Facade：基于调用者 token 的公开 API 入口。

对外稳定契约 = **本类与各子域的方法签名 / 返回类型 / 抛出的 FacadeError**；
内部 URI 只是实现细节。调用方（webview / CLI / 插件上下文）不应自己拼 URI，
否则 URI 语法一改就全线漂移。

身份是构造期绑定的 token：每个方法都按它鉴权（``SecurityManager.check`` 仍
只在 ``UriRegistry.resolve`` 内调用一次），``bind()`` 派生换身份的 facade。

环境（assets 根、Library、任务目录……）不由调用方注入 —— 与 token 一样属于
调用链的上下文，由 origin / runner 从 ``Session`` 取。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, TypeVar, cast

from lectora.components.resource.component import UriRegistryComponent
from lectora.components.resource.uri import Response
from .base import Domain

if TYPE_CHECKING:  # 仅类型：子域在属性里惰性 import（避免循环）
    from lectora.components.resource.uri import UriRegistry
    from lectora.components.security import TokenLike
    from .assets import AssetsDomain
    from .config import ConfigDomain
    from .content import ContentDomain
    from .contributions import ContributionsDomain
    from .external import ExternalDomain
    from .fonts import FontsDomain
    from .tasks import TasksDomain
    from .tokens import TokensDomain


_D = TypeVar("_D", bound=Domain)


class Facade:
    """公开 API 门面：token 决定"能做什么"，子域决定"做什么"。

    ::

        facade = Facade(token)
        chapter = facade.content.read("Halu/1001/0001")
        facade.assets.json("assets/sources/ns:book/constants.json")

    ``registry`` 通常省略：惰性取 ``Session.current().get[UriRegistryComponent]()``；
    显式传入只用于脱离 Session 的测试与工具。
    """

    __slots__ = ("_token", "_registry", "_domains")

    def __init__(self, token: "TokenLike | None" = None, *,
                 registry: "UriRegistry | None" = None) -> None:
        self._token = token
        self._registry = registry
        self._domains: dict[str, Domain] = {}

    # ------------------------------------------------------------------ #
    # 身份
    # ------------------------------------------------------------------ #

    @property
    def token(self) -> "TokenLike | None":
        """构造期绑定的调用者身份（``None`` = 未携带，所有调用都会被拒）。"""
        return self._token

    def bind(self, token: "TokenLike | None") -> "Facade":
        """派生一个换身份、共用同一 registry 的 facade。"""
        return Facade(token, registry=self._registry)

    @property
    def registry(self) -> "UriRegistry":
        """内部 URI 注册表（惰性取环境）。"""
        if self._registry is None:
            from lectora.core.session import Session
            self._registry = Session.current().get[UriRegistryComponent]()
        return self._registry

    # ------------------------------------------------------------------ #
    # 逃生门
    # ------------------------------------------------------------------ #

    def invoke(self, uri: str, /, **params: Any) -> Response:
        """原样调用内部 URI（**Native API：不保证 URI 语法长期稳定**）。

        子域方法才是稳定契约。这里保留逃生门只为内部工具、诊断与确有必要的
        新能力试用；升级可能改 runner / origin / path 语法，依赖它就要接受
        随之调整。成功返 ``Response``（不抛），失败也返 ``Response``。
        """
        return self.registry.resolve(uri, token=self._token, **params)

    # ------------------------------------------------------------------ #
    # 子域
    # ------------------------------------------------------------------ #

    def _domain(self, key: str, factory: "Callable[[Facade], _D]") -> "_D":
        obj = self._domains.get(key)
        if obj is None:
            obj = factory(self)
            self._domains[key] = obj
        return cast("_D", obj)

    @property
    def content(self) -> "ContentDomain":
        """章节 / 目录 / 搜索 / 计数 / 导航。"""
        from .content import ContentDomain
        return self._domain("content", ContentDomain)

    @property
    def assets(self) -> "AssetsDomain":
        """assets 区（sources / plugins / modules / shared / cache / local）。"""
        from .assets import AssetsDomain
        return self._domain("assets", AssetsDomain)

    @property
    def config(self) -> "ConfigDomain":
        """配置内容（导出格式定义）。"""
        from .config import ConfigDomain
        return self._domain("config", ConfigDomain)

    @property
    def fonts(self) -> "FontsDomain":
        """本机字体清单。"""
        from .fonts import FontsDomain
        return self._domain("fonts", FontsDomain)

    @property
    def external(self) -> "ExternalDomain":
        """外部 URL（只标注，不下载）。"""
        from .external import ExternalDomain
        return self._domain("external", ExternalDomain)

    @property
    def tasks(self) -> "TasksDomain":
        """任务快照查询、导出任务创建与取消。"""
        from .tasks import TasksDomain
        return self._domain("tasks", TasksDomain)

    @property
    def tokens(self) -> "TokensDomain":
        """token 管理（列表 / 查询 / 签发 / 校验 / 续期 / 吊销 / 清理）。"""
        from .tokens import TokensDomain
        return self._domain("tokens", TokensDomain)

    @property
    def contributions(self) -> "ContributionsDomain":
        """登记项（模块 / 源 / 格式 / 脚本 / bundle）的读与动态层写。"""
        from .contributions import ContributionsDomain
        return self._domain("contributions", ContributionsDomain)

    def __repr__(self) -> str:
        return f"Facade(token={self._token!r})"


__all__ = ["Facade"]
