# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件脚本：声明、入口与**受限身份**。

脚本是插件提供的「一次性动作」（加书 / 清缓存这类运维动作），与模块的区别是它
不参与 pipeline：拿到 ``argv`` 自己解析、返回退出码。三条约束：

1. **声明式**：:class:`ScriptManifest` 声明名字 / 描述 / 用法 / 所需 URI 权限 ——
   ``scripts list`` / ``info`` 只读声明就能展示，不必加载插件代码；
2. **受限身份**：脚本不拿进程全权。框架用声明里的 ``uri_permissions`` 由 CLI
   管理身份派生一枚 EPHEMERAL 子 token（相对名 ``script/<ns>/<id>/<随机段>``，
   完整名带签发节点前缀），脚本只能经 ``ctx.reader`` 读写资源；声明为空 =
   **空权限** token（碰不到任何资源），**不**静默给全权；
3. **fail-closed 上下文**：:class:`ScriptContext` 只暴露下面列出的能力，其余
   属性访问即 ``AttributeError``（与 ``module/context.py::PluginContext`` 同一
   套路）；代码本身在宿主进程内以完整 Python 语义执行。
"""
from __future__ import annotations
from lectora.core.session import Session

import json
import logging
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Optional

from lectora.components.config import ConfigError
from lectora.typecheck import FreeDict
from lectora.utils.console import Progress, ProgressSink, get_logger
from lectora.utils.identifier import Identifier
from lectora.utils.permissions import (contribution_write_unsafe,
                                       resolve_placeholders)

if TYPE_CHECKING:  # 仅类型：运行期懒 import（避免与 resource / security 循环）
    from lectora.facade import Facade
    from lectora.components.contribution import ContributionWriteView
    from lectora.components.security import TokenLike

_log = get_logger("plugin.script")

#: 脚本子 token 的默认 TTL（秒）；与导出子 token（``_EXPORT_TOKEN_TTL``）同量级。
SCRIPT_TOKEN_TTL = 30 * 60.0


@dataclass
class ScriptManifest:
    """脚本声明（``scripts list`` / ``info`` 的唯一数据源）。"""

    #: 标识的裸名部分（与 ``Identifier`` 的 name 同义；限定名 = ``ns:id``）。
    id: str
    #: **供人读取**的名字（可省；展示层缺省回落 id）。
    name: str = ""
    description: str = ""
    usage: str = ""
    #: 本脚本运行所需的 URI 权限（``{ns}`` / ``{name}`` 占位，见 lectora.utils.permissions）
    uri_permissions: tuple[str, ...] = ()

    def resolve_uri_permissions(self, ns: str = "",
                                name: str = "") -> tuple[str, ...]:
        """按调用现场替换占位符（与模块共用同一实现）。"""
        return resolve_placeholders(self.uri_permissions, ns, name)


@dataclass
class PluginScript:
    """一件脚本：声明 + 入口。

    ``run(ctx, argv) -> int``：``argv`` 是用户在目标名之后写的参数原样列表
    （``--`` 之后的内容也含在内），返回值即退出码 —— 参数怎么解析、什么算失败，
    都由脚本自己决定。
    """

    manifest: ScriptManifest
    run: Callable[["ScriptContext", list[str]], int]


class ScriptContext:
    """脚本视图：脚本能动的东西**只有**这里列出的几项。

    与 :class:`..module.context.PluginContext` 同一套路（``__slots__`` +
    fail-closed ``__getattr__``）：``assets_dir`` / ``root_token`` /
    ``cli_token`` / ``vfs`` / ``config`` 这类东西不下发 —— 脚本访问资源一律经
    ``ctx.reader``（公开 API + 自己的受限 token）。
    """

    __slots__ = ("_reader", "_ident", "_settings", "_log", "_progress")

    def __init__(self, *, reader: "Facade", ident: Identifier,
                 settings: Optional[FreeDict] = None,
                 log: Optional[logging.Logger] = None,
                 progress: Optional["ProgressSink"] = None) -> None:
        self._reader = reader
        self._ident = ident
        self._settings = dict(settings or {})
        self._log = log or get_logger(f"plugin.script.{ident.namespace}")
        self._progress = progress

    # ------------------------------------------------------------------ #
    # 暴露的能力
    # ------------------------------------------------------------------ #

    @property
    def reader(self) -> "Facade":
        """公开 API 入口（已绑定本次运行的受限 token）。"""
        return self._reader

    @property
    def ident(self) -> Identifier:
        """脚本标识（``ns:bare``）。"""
        return self._ident

    @property
    def plugin(self) -> str:
        """所属插件命名空间。"""
        return self._ident.namespace

    @property
    def name(self) -> str:
        """脚本名（不含命名空间）。"""
        return self._ident.name

    @property
    def log(self) -> logging.Logger:
        """本脚本的 logger（``ctx.log.info(...)`` / ``ctx.log.error(...)``）。"""
        return self._log

    def progress(self, message: str = "", *, done: int = 0,
                 total: int = 0) -> None:
        """上报一条脚本进度（可选 ``done/total``）。

        只给 ``message`` → 状态栏文案；给 ``done/total`` → 计入任务进度。
        """
        if self._progress is None:
            if message:
                self._log.info(message)
            return
        if total or done:
            self._progress(Progress(phase="progress", done=done,
                                    total=total, current=message))
        elif message:
            self._progress(Progress(phase="info", message=message))

    @property
    def settings(self) -> FreeDict:
        """插件配置（``data/plugins/<ns>.json``）的**只读快照**。

        改它不会落盘 —— 要改配置请用 ``plugins config set``。
        """
        return dict(self._settings)

    def contribute(self, kind: str, ident: "Identifier | str",
                   data: FreeDict, *,
                   name: str = "",
                   description: str = "") -> "ContributionWriteView":
        """把一条**数据型**贡献写进本插件的动态层。

        走 ``facade.contributions.add``，**没有第二条写路径**：鉴权、类别白名单、
        命名空间约束都在 URI 那侧（``resource/origins.py::_resolve_contribution``）。
        脚本「能改什么」因此可以从它声明的 ``uri_permissions`` 里读出来。

        - ``ident``：``Identifier`` 或 ``ns:bare`` / 裸名（裸名按本插件命名空间）；
        - ``data``：内联载荷（数据源条目 / 导出格式定义）；
        - 返回写入后的视图（``id`` / ``kind`` / ``source`` / ``replaced`` …）；
        - 权限不够 / 类别不可写 / 跨命名空间 → ``ConfigError``，并附上该声明的权限。
        """
        from lectora.facade import FacadeError

        ident_obj = (
            ident if isinstance(ident, Identifier)
            else Identifier.parse(str(ident),
                                  default_namespace=self._ident.namespace))
        if not isinstance(data, dict):
            raise ConfigError(
                f"contribute 的载荷必须是对象：{type(data).__name__}")
        try:
            view = self._reader.contributions.add(
                kind, ident_obj.namespace, ident_obj.name, data,
                name=name, description=description)
        except FacadeError as e:
            wanted = (f"get://contribution/dynamic/new/{kind}/"
                      f"{ident_obj.namespace}/{ident_obj.name}")
            raise ConfigError(
                f"贡献写入被拒绝（{e.code}）：{e.message}"
                f"；确需写入请在 plugin.json 的 uri_permissions 里声明 {wanted}"
            ) from e
        _log.info("脚本 %s 追加贡献：%s %s%s", self._ident.qualified, kind,
                  ident_obj, "（覆盖）" if view["replaced"] else "")
        return view

    # ------------------------------------------------------------------ #
    # fail-closed
    # ------------------------------------------------------------------ #

    def __getattr__(self, name: str) -> Any:
        raise AttributeError(
            f"脚本上下文不提供 {name!r}：脚本请经 ctx.reader 访问资源、"
            f"经 ctx.contribute 追加本地贡献（core 层对象不下发）")

    def __setattr__(self, name: str, value: Any) -> None:
        if name not in ScriptContext.__slots__:
            raise AttributeError(
                f"脚本上下文不提供 {name!r}：脚本请经 ctx.reader 访问资源、"
                f"经 ctx.contribute 追加本地贡献（core 层对象不下发）")
        object.__setattr__(self, name, value)

    def __repr__(self) -> str:
        return f"ScriptContext({self._ident.qualified})"


def derive_script_token(root: Optional["TokenLike"], plugin_ns: str,
                        script: PluginScript, *,
                        ttl: float = SCRIPT_TOKEN_TTL) -> Optional["TokenLike"]:
    """由调用者身份派生脚本用的**最小权限** token（EPHEMERAL + 有限 TTL）。

    生产调用方是 CLI 命令节点身份（不是 ROOT）：

    - 权限 = ``ScriptManifest.resolve_uri_permissions(ns, name)``；先把
      **没钉死自身命名空间的 contribution 写权限**整条丢弃（见
      :func:`lectora.utils.permissions.contribution_write_unsafe`），再过一遍
      ``granted_subset`` 收敛（"派生不得放大"由后者兜底）；
    - 名字 ``script/<ns>/<脚本 id>/<随机段>``：可读、天然唯一（脚本可重复运行）；
    - TTL 夹紧到父 token 的剩余寿命（留 1 秒余量，避免毫秒级推进越界）。

    ``root`` 缺失 / 父已过期或不可识别 → ``None``：调用方据此 fail-closed 报错，
    不降级放行。
    """
    if root is None:
        return None
    if ttl <= 0:
        raise ValueError(f"脚本 token 的 TTL 必须为正数：{ttl!r}")

    from lectora.components.security.component import SecurityComponent
    from lectora.components.security import TokenKind

    sec = Session.current().get[SecurityComponent]()
    info = sec.lookup(root)
    if info is None:
        _log.warning("脚本派生父 token 不可识别 / 已过期，拒绝签发")
        return None

    wanted = script.manifest.resolve_uri_permissions(plugin_ns,
                                                     script.manifest.id)
    unsafe = [p for p in wanted
              if contribution_write_unsafe(p, plugin_ns)]
    if unsafe:
        _log.warning("脚本 %s:%s 的权限声明未钉死命名空间，已丢弃：%s",
                     plugin_ns, script.manifest.id, unsafe)
        wanted = tuple(p for p in wanted if p not in unsafe)

    grants = sec.granted_subset(root, wanted)
    lost = [p for p in wanted if p not in grants]
    if lost:
        _log.warning("脚本 %s:%s 的权限声明超出调用者授权，已收窄：%s",
                     plugin_ns, script.manifest.id, lost)

    if info.expires_at > 0:
        remain = info.expires_at - time.time() - 1.0
        if remain <= 0:
            _log.warning("脚本派生父 token 只剩不到 1 秒，拒绝签发")
            return None
        ttl = min(ttl, remain)

    return sec.derive(root, grants, kind=TokenKind.EPHEMERAL,
                      name=f"script/{plugin_ns}/{script.manifest.id}/"
                           f"{secrets.token_urlsafe(8)}",
                      ttl=ttl,
                      note=f"script:{plugin_ns}:{script.manifest.id}")


__all__ = ["SCRIPT_TOKEN_TTL", "ScriptManifest", "PluginScript",
           "ScriptContext", "derive_script_token"]
