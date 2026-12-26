# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""令牌域：token 的查询 / 签发 / 校验 / 续期 / 吊销 / 清理。

所有操作都由**当前 facade 身份**发起：``derive`` 只能签发子集，``@self``
系列锁定调用者自身。``tokens/list`` / ``prune`` 不在默认权限集里，需要显式授权。
"""
from __future__ import annotations

import urllib.parse
from typing import TYPE_CHECKING, Any, Optional, Sequence, Union, cast

from lectora.components.resource.origins import TokenInfoView
from lectora.components.resource.types import ERROR_CODE_MALFORMED
from lectora.components.security import RenewPolicy, TokenKind, TokenStr
from .base import Domain, path_segment
from .errors import FacadeError

if TYPE_CHECKING:  # 仅类型：security 在运行期只用到 TokenKind / TokenStr
    from lectora.components.security import TokenLike


def _name_path(name: str) -> str:
    """限定名 → URI 路径：``/`` 保持分段（区语义靠它），其余字符按需转义。

    合法名字（字符表内）在这里是恒等变换；用户手输的名字（如 ``revoke``）也
    不会把空格 / ``#`` 带进 URI 结构。
    """
    return urllib.parse.quote(str(name or "").strip("/"), safe="/:@")


def _permission_list(perms: "Union[Sequence[str], str]") -> str:
    items = (perms.split(",") if isinstance(perms, str) else list(perms))
    return ",".join(str(p).strip() for p in items if str(p).strip())


class TokensDomain(Domain):
    """token 管理面。"""

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #

    def list(self, *, name: str = "",
             kind: "Union[TokenKind, str, None]" = None) -> list[TokenInfoView]:
        """列出 token 元数据（已排除 ROOT 与 ``internal:`` 内部身份）。

        ``name`` 按名字区过滤：该名及其全部后代。
        """
        params: dict[str, str] = {}
        if name:
            params["name"] = name
        if kind is not None:
            params["kind"] = (kind.value if isinstance(kind, TokenKind)
                              else str(kind))
        return self._call("get://security/tokens/list", **params)

    def query(self, token: "TokenLike") -> TokenInfoView:
        """按 token 的限定名查元数据。"""
        return self._call(
            f"get://security/tokens/query/{_name_path(token.name)}")

    def query_self(self) -> TokenInfoView:
        """查调用者自身的元数据。"""
        return self._call("get://security/tokens/query/@self")

    def query_digest(self, digest_prefix: str) -> TokenInfoView:
        """按 digest 前缀查单条（前缀至少 8 位、全局唯一）。"""
        return self._call(
            "get://security/tokens/query/@digest/"
            f"{path_segment(digest_prefix)}")

    # ------------------------------------------------------------------ #
    # 签发 / 校验
    # ------------------------------------------------------------------ #

    def derive(self, kind: "Union[TokenKind, str]", name: "str | None",
               permissions: "Union[Sequence[str], str]", *,
               ttl: "float | None" = None, note: str = "",
               renew: "Optional[RenewPolicy]" = None) -> TokenStr:
        """由当前身份派生新 token（``kind=root`` 不允许）。

        ``name`` 是相对调用者名字的一段；``None`` = 由 manager 生成随机段。
        ``renew`` 给定时随 token 下发续期策略（仍受父 token 的上限约束）。
        """
        perms = _permission_list(permissions)
        if not perms:
            raise FacadeError.local(
                ERROR_CODE_MALFORMED, "permissions 不能为空（逗号分隔的通配符）")
        params: dict[str, object] = {"permissions": perms}
        if ttl is not None:
            params["ttl"] = ttl
        if note:
            params["note"] = note
        if renew is not None and renew.allowed:
            params["renew"] = "1"
            params["renew_max_duration"] = renew.max_duration
            params["renew_max_expires_at"] = renew.max_expires_at
        path = path_segment(kind.value if isinstance(kind, TokenKind) else kind)
        if name is not None:
            path = f"{path}/{_name_path(name)}"
        return cast(TokenStr, self._call(
            f"get://security/tokens/derive/{path}", **params))

    def test(self, token: "TokenLike", uri: str) -> bool:
        """该 token 是否被授权访问 ``uri``。

        ``uri`` 走 query 串而不是 ``**params``：``resolve`` 的第一个位置参数
        就叫 ``uri``，以关键字传参会撞名。
        """
        wanted = urllib.parse.quote(str(uri or ""), safe="")
        return bool(self._call(
            f"get://security/tokens/test/{_name_path(token.name)}?uri={wanted}"))

    def test_self(self, uri: str) -> bool:
        """调用者自身是否被授权访问 ``uri``。"""
        wanted = urllib.parse.quote(str(uri or ""), safe="")
        return bool(self._call(
            f"get://security/tokens/test/@self?uri={wanted}"))

    def covers(self, token: "TokenLike",
               permissions: "Union[Sequence[str], str]") -> bool:
        """该 token 是否**完整覆盖**这组权限模式（保守判定）。"""
        return bool(self._call(
            f"get://security/tokens/covers/{_name_path(token.name)}",
            permissions=_permission_list(permissions)))

    def covers_self(self, permissions: "Union[Sequence[str], str]") -> bool:
        """调用者自身是否完整覆盖这组权限模式。"""
        return bool(self._call(
            "get://security/tokens/covers/@self",
            permissions=_permission_list(permissions)))

    # ------------------------------------------------------------------ #
    # 续期 / 吊销 / 清理
    # ------------------------------------------------------------------ #

    def renew(self, token: "TokenLike") -> TokenInfoView:
        """按 token 自身策略续期，返回新元数据。"""
        return self._call(
            f"get://security/tokens/renew/{_name_path(token.name)}")

    def renew_self(self) -> TokenInfoView:
        """续期调用者自身。"""
        return self._call("get://security/tokens/renew/@self")

    def revoke(self, name: str) -> bool:
        """按名字区撤销：该名及其全部后代（没有单枚撤销）。"""
        return bool(self._call(
            f"get://security/tokens/revoke/{_name_path(name)}"))

    def revoke_self(self) -> bool:
        """撤销调用者自身的名字区。"""
        return bool(self._call("get://security/tokens/revoke/@self"))

    def prune(self) -> int:
        """清理过期 token，返回清理条数。"""
        return int(self._call("get://security/tokens/prune"))


__all__ = ["TokensDomain"]
