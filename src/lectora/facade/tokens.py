# -*- coding: utf-8 -*-
"""令牌域：token 的查询 / 签发 / 校验 / 续期 / 吊销 / 清理。

所有操作都由**当前 facade 身份**发起：``derive`` 只能签发子集，``@self``
系列锁定调用者自身。``tokens/list`` / ``prune`` 不在默认权限集里，需要显式授权。
"""
from __future__ import annotations

import urllib.parse
from typing import TYPE_CHECKING, Any, Sequence, Union, cast

from lectora.components.resource.origins import TokenInfoView
from lectora.components.resource.types import ERROR_CODE_MALFORMED
from lectora.components.security import TokenKind, TokenStr
from .base import Domain, path_segment
from .errors import FacadeError

if TYPE_CHECKING:  # 仅类型：security 在运行期只用到 TokenKind / TokenStr
    from lectora.components.security import TokenLike


def _token_path(token: "TokenLike") -> str:
    """token 文本 → ``<kind:prefix>/<data>`` 两段（data 自带斜杠时不再切）。"""
    head, _, data = str(token).partition("/")
    return f"{path_segment(head)}/{path_segment(data)}"


def _permission_list(perms: "Union[Sequence[str], str]") -> str:
    items = (perms.split(",") if isinstance(perms, str) else list(perms))
    return ",".join(str(p).strip() for p in items if str(p).strip())


class TokensDomain(Domain):
    """token 管理面。"""

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #

    def list(self, *, prefix: str = "",
             kind: "Union[TokenKind, str, None]" = None) -> list[TokenInfoView]:
        """列出 token 元数据（已排除 ROOT 与 ``internal:`` 内部身份）。"""
        params: dict[str, str] = {}
        if prefix:
            params["prefix"] = prefix
        if kind is not None:
            params["kind"] = (kind.value if isinstance(kind, TokenKind)
                              else str(kind))
        return self._call("get://security/tokens/list", **params)

    def query(self, token: "TokenLike") -> TokenInfoView:
        """按 token 文本查元数据。"""
        return self._call(f"get://security/tokens/query/{_token_path(token)}")

    def query_self(self) -> TokenInfoView:
        """查调用者自身的元数据。"""
        return self._call("get://security/tokens/query/@self")

    def query_digest(self, prefix: str,
                     digest_prefix: str) -> TokenInfoView:
        """按区 + digest 前缀查单条（前缀至少 8 位、同区唯一）。"""
        return self._call(
            "get://security/tokens/query/@digest/"
            f"{path_segment(prefix)}/{path_segment(digest_prefix)}")

    # ------------------------------------------------------------------ #
    # 签发 / 校验
    # ------------------------------------------------------------------ #

    def derive(self, kind: "Union[TokenKind, str]", prefix: str,
               permissions: "Union[Sequence[str], str]", *,
               ttl: "float | None" = None, note: str = "") -> TokenStr:
        """由当前身份派生新 token（``kind=root`` 不允许）。"""
        perms = _permission_list(permissions)
        if not perms:
            raise FacadeError.local(
                ERROR_CODE_MALFORMED, "permissions 不能为空（逗号分隔的通配符）")
        params: dict[str, object] = {"permissions": perms}
        if ttl is not None:
            params["ttl"] = ttl
        if note:
            params["note"] = note
        return cast(TokenStr, self._call(
            "get://security/tokens/derive/"
            f"{path_segment(kind.value if isinstance(kind, TokenKind) else kind)}"
            f"/{path_segment(prefix)}", **params))

    def test(self, token: "TokenLike", uri: str) -> bool:
        """该 token 是否被授权访问 ``uri``。

        ``uri`` 走 query 串而不是 ``**params``：``resolve`` 的第一个位置参数
        就叫 ``uri``，以关键字传参会撞名。
        """
        wanted = urllib.parse.quote(str(uri or ""), safe="")
        return bool(self._call(
            f"get://security/tokens/test/{_token_path(token)}?uri={wanted}"))

    def test_self(self, uri: str) -> bool:
        """调用者自身是否被授权访问 ``uri``。"""
        wanted = urllib.parse.quote(str(uri or ""), safe="")
        return bool(self._call(
            f"get://security/tokens/test/@self?uri={wanted}"))

    def covers(self, token: "TokenLike",
               permissions: "Union[Sequence[str], str]") -> bool:
        """该 token 是否**完整覆盖**这组权限模式（保守判定）。"""
        return bool(self._call(
            f"get://security/tokens/covers/{_token_path(token)}",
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
        return self._call(f"get://security/tokens/renew/{_token_path(token)}")

    def renew_self(self) -> TokenInfoView:
        """续期调用者自身。"""
        return self._call("get://security/tokens/renew/@self")

    def revoke(self, token: "TokenLike") -> bool:
        """吊销这一枚 token。"""
        return bool(self._call(
            f"get://security/tokens/revoke/{_token_path(token)}"))

    def revoke_self(self) -> bool:
        """吊销调用者自身。"""
        return bool(self._call("get://security/tokens/revoke/@self"))

    def revoke_zone(self, prefix: str) -> bool:
        """撤销整个分区（``prefix``）下的全部 token。"""
        return bool(self._call(
            f"get://security/tokens/revoke/{path_segment(prefix)}"))

    def revoke_digest(self, prefix: str, digest_prefix: str) -> bool:
        """按区 + digest 前缀吊销单枚。"""
        return bool(self._call(
            "get://security/tokens/revoke/@digest/"
            f"{path_segment(prefix)}/{path_segment(digest_prefix)}"))

    def prune(self) -> int:
        """清理过期 token，返回清理条数。"""
        return int(self._call("get://security/tokens/prune"))


__all__ = ["TokensDomain"]
