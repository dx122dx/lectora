# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""浏览器授权域：权限组、人工核对码与并发询问门。"""
from __future__ import annotations

import re
import threading
from typing import Any, Iterable, Optional

from lectora.components.security import RenewPolicy, TokenKind, TokenLike
from lectora.facade import Facade, FacadeError
from lectora.utils.console import (ask_code, ask_confirm, get_logger,
                                   markup_escape, tree_marker)

from .settings import WebviewSettings

_log = get_logger("webview.auth")

# 询问分组键形态（前端生成的随机串）；形态非法 → 当作「独立客户端」
_AUTH_CLIENT_RE = re.compile(r"[0-9a-zA-Z_-]{4,64}")


def auth_groups(settings: WebviewSettings,
                registry: Any = None) -> dict[str, dict[str, Any]]:
    """配置权限组 + 页面/面板声明的所需权限。"""
    groups: dict[str, dict[str, Any]] = {
        gid: {"label": str(g["label"]),
              "permission": list(g["permission"]),
              "type": str(g["type"])}
        for gid, g in settings.auth.groups.items()
    }
    if registry is None:
        return groups
    configured = {p for g in groups.values() for p in g["permission"]}
    for kind, items in (("page", registry.pages), ("panel", registry.panels)):
        for contrib in items:
            perms = tuple(getattr(contrib.data, "permissions", ()) or ())
            if not perms or all(p in configured for p in perms):
                continue
            ns = contrib.ident.namespace
            bare = contrib.ident.name
            gid = f"ui.{kind}.{ns}.{bare}"
            label = str(getattr(contrib.data, "title", "") or bare)
            groups[gid] = {
                "label": f"插件{('页面' if kind == 'page' else '面板')}：{label}",
                "permission": list(perms),
                "type": "default",
            }
            configured.update(perms)
    return groups


def auth_menu(groups: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"id": gid, "label": str(g.get("label") or gid),
         "permission": [str(p) for p in (g.get("permission") or ())],
         "type": str(g.get("type") or "optional")}
        for gid, g in groups.items()
    ]


def resolve_permissions(ids: Optional[Iterable[str]],
                        groups: dict[str, dict[str, Any]]
                        ) -> tuple[tuple[str, ...], tuple[str, ...]]:
    wanted = {str(x) for x in (ids or ())}
    picked: list[str] = []
    permissions: list[str] = []
    for gid, g in groups.items():
        if str(g.get("type") or "optional") != "required" and gid not in wanted:
            continue
        picked.append(gid)
        for p in (g.get("permission") or ()):
            if p not in permissions:
                permissions.append(str(p))
    return tuple(picked), tuple(permissions)


def _fmt_ttl(seconds: float) -> str:
    for unit, size in (("天", 86400), ("小时", 3600), ("分钟", 60)):
        if seconds >= size:
            return f"{seconds / size:g} {unit}"
    return f"{int(seconds)} 秒"


def permission_lines(picked: tuple[str, ...],
                     groups: dict[str, dict[str, Any]],
                     ttl: float = 0, max_ttl: float = 0) -> list[str]:
    lines: list[str] = []
    if not picked:
        return ["[yellow]未指定权限组，只授予必选组。[/yellow]"]
    marker = tree_marker()
    lines = ["[bold]申请的权限组：[/bold]"]
    for gid in picked:
        g = groups.get(gid) or {}
        label = markup_escape(str(g.get("label") or gid))
        lines.append(f"[cyan]{marker}[/cyan] [bold]{label}[/bold]")
        for p in (g.get("permission") or ()):
            item = markup_escape(str(p))
            lines.append(f"    [cyan]{marker}[/cyan] [dim]{item}[/dim]")
    if ttl > 0:
        tail = (f"有效期 {_fmt_ttl(ttl)}（{int(ttl)} 秒）；页面会自动续期"
                + (f"，最长不超过签发起 {_fmt_ttl(max_ttl)}。"
                   if max_ttl > 0 else "，无绝对上限。"))
    else:
        tail = "未设置过期时间（不会自动续期）。"
    lines.append(f"[dim]{tail}[/dim]")
    return lines


def cookie_max_age(settings: WebviewSettings) -> Optional[float]:
    max_ttl = settings.auth.token_max_ttl
    if max_ttl > 0:
        return float(max_ttl)
    days = settings.auth.cookie_days
    return float(days) * 86400.0 if days > 0 else None


class AuthGate:
    """授权询问：同 client 只问一次，异 client 排队各自问。"""

    _WAIT_TIMEOUT = 300.0
    _MAX_ROUNDS = 5

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._asking = False
        self._allowed = False
        self._asking_client = ""
        self._asking_code = ""

    def decide(self, permissions: tuple[str, ...],
               lines: Optional[list[str]], *, code: str, client_id: str,
               parent: Optional[TokenLike] = None,
               ttl: Optional[float] = None,
               renew: Optional[RenewPolicy] = None,
               code_len: int = 0, shown: bool = True) -> str:
        for _ in range(self._MAX_ROUNDS):
            mine = False
            allowed = False
            with self._cv:
                if self._asking:
                    if client_id and self._asking_client == client_id:
                        while self._asking:
                            self._cv.wait(timeout=self._WAIT_TIMEOUT)
                            if self._asking:
                                return ""
                        if self._asking_code != code:
                            return ""
                        allowed = self._allowed
                    else:
                        while self._asking:
                            self._cv.wait(timeout=self._WAIT_TIMEOUT)
                            if self._asking:
                                return ""
                        continue
                else:
                    self._asking = True
                    self._asking_client = client_id
                    self._asking_code = code
                    mine = True
            if mine:
                allowed = self._ask(lines, code, code_len, shown)
            if not allowed:
                return ""
            return self._mint(parent, permissions, ttl=ttl, renew=renew)
        return ""

    def _ask(self, lines: Optional[list[str]], code: str, code_len: int,
             shown: bool) -> bool:
        allowed = False
        try:
            if code_len > 0:
                allowed = ask_code("允许本地阅读器访问资源？", lines, code,
                                   shown=shown)
            else:
                allowed = ask_confirm("允许本地阅读器访问资源？", lines)
        finally:
            with self._cv:
                self._allowed = allowed
                self._asking = False
                self._cv.notify_all()
        return allowed

    @staticmethod
    def _mint(parent: Optional[TokenLike], permissions: tuple[str, ...],
              ttl: Optional[float] = None,
              renew: Optional[RenewPolicy] = None) -> str:
        if parent is None:
            _log.warning("未携带签发父身份，拒绝签发浏览器 token")
            return ""
        try:
            token = Facade(parent).tokens.derive(
                TokenKind.PERSISTENT, None, permissions, ttl=ttl,
                note="browse", renew=renew)
        except FacadeError as e:
            _log.warning("签发浏览器 token 失败：%s", e.message)
            return ""
        return str(token)


AUTH_GATE = AuthGate()


__all__ = [
    "AUTH_GATE", "AuthGate", "_AUTH_CLIENT_RE", "auth_groups", "auth_menu",
    "cookie_max_age", "permission_lines", "resolve_permissions",
]
