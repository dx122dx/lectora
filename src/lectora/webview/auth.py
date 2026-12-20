# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""授权域：权限组解析、人工核对码与并发询问门。"""
from __future__ import annotations

import re
import threading
from typing import Any, Iterable, Optional, cast

from lectora.components.config import ASKING_CODE_MAX_LEN, DEFAULT_AUTH_GROUPS, AuthGroupSpec
from lectora.components.config.component import ConfigComponent
from lectora.utils.console import (ask_code, ask_confirm, get_logger, markup_escape,
                            tree_marker, warn_once)
from lectora.core.session import Session
from lectora.components.security.component import SecurityComponent
from lectora.components.security import RenewPolicy, TokenKind, TokenLike
from .contracts import AuthMenuEntry

_log = get_logger("webview")

# browse token 的单次有效期 / 续期绝对上限（秒）：环境缺失时的兜底默认值，
# 与 config.py 的 server.auth.token-ttl / token-max-ttl 默认值一致。
_AUTH_TTL_DEFAULT = 86400
_AUTH_MAX_TTL_DEFAULT = 2592000

# 人工核对码：位数由 server.auth.asking-code.length 决定
# （0 = 不使用核对码，退回 y/N 确认；浏览器显示 → 终端手敲比对）
_AUTH_CODE_DEFAULT_LEN = 6
# 询问分组键的形态（前端生成的随机串）；形态非法 → 当作「独立客户端」
_AUTH_CLIENT_RE = re.compile(r"[0-9a-zA-Z_-]{4,64}")


# ``/api/auth/check`` 的探针 URI：必须落在**任何一次签发都必然包含**的
# 权限上（required 组 manage 的 ``@self``）。依赖 default 组会让 `authed`
# 随用户勾选变 False → 前端把"已授权"误判成"未授权"、反复弹授权面板。
# 与 ``/api/auth/info`` 用同一个探针。
_AUTH_PROBE = "get://security/tokens/query/@self"


# =========================================================================== #
# 授权申请：权限组（config.json 的 server.auth.groups）+ 询问单飞
# =========================================================================== #
#
# 权限组在 config.json 里定义（``server.auth.groups``：组名 → ``{label,
# permission[], type}``）；本模块只负责读取与解析：
#
# - ``required`` 组**始终**随任何一次签发一起授予（前端也会锁住勾选框）；
# - ``default`` 组默认勾选、``optional`` 默认不勾（都是前端交互）；
# - 未知组名直接丢弃（客户端不能自造通配符）。
#
# 鉴权唯一入口仍是 ``UriRegistry.resolve`` 内部的 ``SecurityManager.check``
# —— 本模块不做任何"是否已授权"的判定。


def _auth_settings() -> Any:
    """进程环境里的 ``config.snapshot.server.auth`` 段（环境缺失 → None）。"""
    env = Session.maybe_current()
    if env is None:
        warn_once(_log, "auth.no-session",
                  "环境缺失：网页授权退回内置默认权限组")
        return None
    return env.get[ConfigComponent]().snapshot.server.auth


def _auth_groups() -> dict[str, AuthGroupSpec]:
    """当前权限组表：``server.auth.groups``（环境缺失 → 内置默认）。"""
    auth = _auth_settings()
    groups = auth.groups if auth is not None else None
    if isinstance(groups, dict) and groups:
        return cast(dict[str, AuthGroupSpec], groups)
    return DEFAULT_AUTH_GROUPS


def _auth_cookie_days() -> int:
    """授权 cookie 的兜底有效天数（0 = 会话级）。"""
    auth = _auth_settings()
    return auth.cookie_days if auth is not None else 30


def _auth_token_ttl() -> int:
    """browse token 单次有效期（秒；0 = 不过期）。"""
    auth = _auth_settings()
    return auth.token_ttl if auth is not None else _AUTH_TTL_DEFAULT


def _auth_token_max_ttl() -> int:
    """token 续期的绝对上限（秒；0 = 不限制）。"""
    auth = _auth_settings()
    return auth.token_max_ttl if auth is not None else _AUTH_MAX_TTL_DEFAULT


def _auth_cookie_max_age() -> Optional[float]:
    """cookie 存活秒数（``None`` = 会话级）。

    跟随 token 的**绝对上限**：token 能续到 ``token-max-ttl``，cookie 就得活
    同样久 —— 否则 cookie 先被浏览器丢掉，自动续期链路直接断掉。上限为 0
    （不限制）时退回 ``cookie-days``；两者都为 0 才是会话级。
    """
    max_ttl = _auth_token_max_ttl()
    if max_ttl > 0:
        return float(max_ttl)
    days = _auth_cookie_days()
    return float(days) * 86400.0 if days > 0 else None


def _fmt_ttl(seconds: float) -> str:
    """秒 → 人话（天 / 小时 / 分钟 / 秒），用于控制台提示行。"""
    for unit, size in (("天", 86400), ("小时", 3600), ("分钟", 60)):
        if seconds >= size:
            return f"{seconds / size:g} {unit}"
    return f"{int(seconds)} 秒"


def _auth_code_len() -> int:
    """人工核对码位数（``server.auth.asking-code.length``；0 = 不使用）。

    环境缺失 → 默认 6；AppConfig 已保证非负（负数在构造期报错）。
    """
    auth = _auth_settings()
    n = (auth.asking_code.length if auth is not None
         else _AUTH_CODE_DEFAULT_LEN)
    if n > ASKING_CODE_MAX_LEN:
        # 配置层已 fail-fast；这里兜住任何绕过配置校验的路径 —— 位数会被
        # 前端拿去分配内存（离谱值会让页面直接崩），对外只报上限值。
        _log.warning("核对码位数 %d 超出上限 %d，按上限处理",
                     n, ASKING_CODE_MAX_LEN)
        return ASKING_CODE_MAX_LEN
    return n


def _auth_code_shown() -> bool:
    """核对码是否打印到服务端控制台（浏览器窗口**始终**显示核对码）。"""
    auth = _auth_settings()
    return auth.asking_code.shown_in_console if auth is not None else True


def _auth_menu() -> list[AuthMenuEntry]:
    """可申请的权限组菜单（前端按 type 渲染勾选框）。"""
    return [
        {"id": gid,
         "label": str(g.get("label") or gid),
         "permission": [str(p) for p in (g.get("permission") or ())],
         "type": str(g.get("type") or "optional")}
        for gid, g in _auth_groups().items()
    ]


def _resolve_permissions(ids: Optional[Iterable[str]]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """勾选的组名 → ``(有效组名, 通配符授权模式)``。

    - ``required`` 组始终授予（勾不勾都一样；前端锁定勾选框）；
    - 未知组名直接丢弃（客户端不能自造通配符）；
    - 顺序按 config 里组的定义顺序，去重。
    """
    wanted = {str(x) for x in (ids or ())}
    picked: list[str] = []
    permissions: list[str] = []
    for gid, g in _auth_groups().items():
        if str(g.get("type") or "optional") != "required" and gid not in wanted:
            continue
        picked.append(gid)
        for p in (g.get("permission") or ()):
            if p not in permissions:
                permissions.append(str(p))
    return tuple(picked), tuple(permissions)


def _permission_lines(picked: tuple[str, ...], ttl: float = 0,
                      max_ttl: float = 0) -> list[str]:
    """控制台询问用的说明行：``▸`` 树状列表（组名 + 组内授权模式）。

    出参是**已排版**的 rich 标记行，由 ``utils.console`` 的 ``ask_confirm`` /
    ``ask_code`` 原样打印；用户可控的组名 / 模式一律
    :func:`..utils.console.markup_escape` 转义后再拼进标记里。

    ``ttl`` / ``max_ttl`` 是本次签发的有效期与续期上限（秒；0 = 不限制）：
    用户有权知道授出去的凭证能活多久、会不会自动续。
    """
    groups = _auth_groups()
    if not picked:
        return ["[yellow]未指定权限组，只授予必选组。[/yellow]"]
    marker = tree_marker()          # ▸（码页编不出时自动降级为 ◆ / -）
    lines: list[str] = ["[bold]申请的权限组：[/bold]"]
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


class _AuthGate:
    """授权询问：同 client 只问一次（token 各自签发），异 client 排队各自问。

    - 浏览器并发发多个 ``/api/auth/request``（首屏 tree / formats /
      chapter 各一次）会叠出多个询问，控制台排版错乱 —— 同一
      ``client_id`` 的并发申请共享同一次询问；
    - 用户只答了一次，先答中的那个拿到 token，其余请求各自再问一次、
      拿到 n → 全部 403（客户端看到"其余均会报错"）—— 等待者复用
      同一次**决定**，**共享的是「用户决定」而不是 token**：每个调用者按
      自己的权限组各自派生 token，不同权限集绝不混发同一枚。

    ``code`` 是**人工核对码**（位数 = ``server.auth.asking-code.length``，
    0 = 不使用）：浏览器窗口显示、终端要求手敲同一个号码（只用于人工比对，
    不是鉴权因子），防止误批准别的窗口 / 客户端的申请。异 ``client_id`` 的
    申请**不复用**别人的决定：等当前询问结束后重新争询问位，用自己的码再问
    一次；同 client 但码不一致同样拒绝（fail-closed）。
    """

    _WAIT_TIMEOUT = 300.0     # 等待同一次询问结果的上限（秒）
    _MAX_ROUNDS = 5           # 异 client 排队重试上限（防活锁）

    _cv: threading.Condition
    _asking: bool
    _allowed: bool
    _asking_client: str
    _asking_code: str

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
        """按本次申请的权限派生 token；被拒绝 / 核对码不符 / 超时 → ``""``。

        ``parent`` 是签发父身份（由调用链自上而下传入；``None`` = 拒绝签发）。
        ``code_len`` = 核对码位数（0 = 不使用核对码，退回 y/N 确认）；
        ``shown`` = 是否把核对码打印到控制台（浏览器窗口始终显示核对码）。
        """
        for _ in range(self._MAX_ROUNDS):
            mine = False
            allowed = False
            with self._cv:
                if self._asking:
                    if client_id and self._asking_client == client_id:
                        # 同一客户端：共享这一次询问（token 仍各自签发）
                        while self._asking:
                            self._cv.wait(timeout=self._WAIT_TIMEOUT)
                            if self._asking:  # 超时仍未有结果 → 当作拒绝
                                return ""
                        if self._asking_code != code:
                            return ""     # 同 client 但核对码不同 → 不复用
                        allowed = self._allowed
                    else:
                        # 异客户端：等当前询问结束，再自己争询问位（用自己的码）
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
                # 注意：询问必须在锁外进行，否则等待者连临界区都进不来
                allowed = self._ask(lines, code, code_len, shown)
            if not allowed:
                return ""
            return self._mint(parent, permissions, ttl=ttl, renew=renew)
        return ""                 # 排队轮次耗尽 → 拒绝（fail-closed）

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
            # 询问结果与「本次询问的码」都保留，供等待者比对后再复用
            with self._cv:
                self._allowed = allowed
                self._asking = False
                self._cv.notify_all()
        return allowed

    @staticmethod
    def _mint(parent: Optional[TokenLike], permissions: tuple[str, ...],
              ttl: Optional[float] = None,
              renew: Optional[RenewPolicy] = None) -> str:
        """由调用方传入的 CLI 管理身份派生浏览器会话 token（persistent）。

        父身份由 ``serve`` → ``ExportServer`` → 请求处理链自上而下传入；
        ``None`` → 拒绝签发（fail-closed）。每次申请都新建一枚（名字取
        manager 生成的随机段，persistent 落盘，重启后 cookie 仍有效）；
        ``renew`` 是随 token 下发的续期策略。
        """
        if parent is None:
            _log.warning("未携带签发父身份，拒绝签发浏览器 token")
            return ""
        sec = Session.current().get[SecurityComponent]()
        return str(sec.derive(parent, permissions, kind=TokenKind.PERSISTENT,
                              name=None, ttl=ttl, note="browse",
                              renew=renew))


_AUTH_GATE = _AuthGate()
