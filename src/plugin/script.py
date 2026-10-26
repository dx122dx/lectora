# -*- coding: utf-8 -*-
"""插件脚本：声明、入口与**受限身份**。

脚本是插件提供的「一次性动作」（加书 / 清缓存这类运维动作），与模块的区别是它
不参与 pipeline：拿到 ``argv`` 自己解析、返回退出码。三条约束：

1. **声明式**：:class:`ScriptManifest` 声明名字 / 描述 / 用法 / 所需 URI 权限 ——
   ``scripts list`` / ``info`` 只读声明就能展示，不必加载插件代码；
2. **受限身份**：脚本不拿进程全权。框架用声明里的 ``uri_permissions`` 由 ROOT
   派生一枚 EPHEMERAL 子 token（前缀按插件分区，便于整区吊销），脚本只能经
   ``ctx.uri`` 读写资源；声明为空 = **空权限** token（碰不到任何资源），
   **不**静默给全权；
3. **fail-closed 上下文**：:class:`ScriptContext` 只暴露下面列出的能力，其余
   属性访问即 ``AttributeError``（与 ``module/context.py::PluginContext`` 同一
   套路：防误用，不是安全边界 —— 进程内脚本仍可 ``import src`` 绕过）。
"""
from __future__ import annotations
from ..core.session import Session

import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Optional

from ..core.config import ConfigError
from ..core.console import Progress, get_logger
from ..core.identifier import Identifier
from ..module.permissions import resolve_placeholders

if TYPE_CHECKING:  # 仅类型：运行期懒 import（避免与 resource / security 循环）
    from ..resource.uri import Response, UriFacade
    from ..security import TokenLike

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
    #: 本脚本运行所需的 URI 权限（``{ns}`` / ``{name}`` 占位，见 module.permissions）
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
    ``ctx.uri``（内部 URI + 自己的受限 token），追加贡献一律经
    ``ctx.contribute``。
    """

    __slots__ = ("_uri", "_ident", "_settings", "_log", "_progress")

    def __init__(self, *, uri: "UriFacade", ident: Identifier,
                 settings: Optional[dict] = None,
                 log: Optional[Callable[[str], None]] = None,
                 progress: Optional[Callable] = None) -> None:
        self._uri = uri
        self._ident = ident
        self._settings = dict(settings or {})
        self._log = log or get_logger(f"plugin.script.{ident.namespace}").info
        self._progress = progress

    # ------------------------------------------------------------------ #
    # 暴露的能力
    # ------------------------------------------------------------------ #

    @property
    def uri(self) -> "UriFacade":
        """内部 URI 入口（已绑定本次运行的受限 token）。"""
        return self._uri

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
    def log(self) -> Callable[[str], None]:
        """写一条信息级日志（``ctx.log("...")``）。"""
        return self._log

    def progress(self, message: str = "", *, done: int = 0,
                 total: int = 0) -> None:
        """上报一条脚本进度（可选 ``done/total``）。

        只给 ``message`` → 状态栏文案；给 ``done/total`` → 计入任务进度。
        """
        if self._progress is None:
            if message:
                self._log(message)
            return
        if total or done:
            self._progress(Progress(phase="progress", done=done,
                                    total=total, current=message))
        elif message:
            self._progress(Progress(phase="info", message=message))

    @property
    def settings(self) -> dict[str, Any]:
        """插件配置（``data/plugins/<ns>.json``）的**只读快照**。

        改它不会落盘 —— 要改配置请用 ``plugins config set``。
        """
        return dict(self._settings)

    def send(self, operation: str, path: str, /, **kwargs: Any) -> "Response":
        """``ctx.send("get", "assets/sources/x:y/constants.json")``。

        等价于 ``ctx.uri.resolve(f"{operation}://{path}", **kwargs)``。
        """
        return self._uri.send(operation, path, **kwargs)

    def contribute(self, kind: str, ident: "Identifier | str", data: dict, *,
                   name: str = "", description: str = "") -> dict:
        """把一条**数据型**贡献写进本插件的动态层（= 一次 URI 操作）。

        等价于::

            ctx.uri.resolve(
                f"get://contribution/dynamic/new/{kind}/{ns}/{bare}",
                description=…, data=json.dumps(data))

        —— 保留这个易用入口，但**没有第二条写路径**：鉴权、类别白名单、命名空间
        约束全在 URI 那侧（``resource/origins.py::_resolve_contribution``）。脚本
        「能改什么」因此可以从它声明的 ``uri_permissions`` 里读出来。

        - ``ident``：``Identifier`` 或 ``ns:bare`` / 裸名（裸名按本插件命名空间）；
        - ``data``：内联载荷（数据源条目 / 导出格式定义）；
        - 返回写入后的视图（``id`` / ``kind`` / ``source`` / ``replaced`` …）；
        - 权限不够 / 类别不可写 / 跨命名空间 → ``ConfigError``，并附上该声明的权限。
        """
        ident_obj = (
            ident if isinstance(ident, Identifier)
            else Identifier.parse(str(ident),
                                  default_namespace=self._ident.namespace))
        if not isinstance(data, dict):
            raise ConfigError(
                f"contribute 的载荷必须是对象：{type(data).__name__}")
        uri = (f"get://contribution/dynamic/new/{kind}/"
               f"{ident_obj.namespace}/{ident_obj.name}")
        resp = self._uri.resolve(
            uri, name=name, description=description,
            data=json.dumps(data, ensure_ascii=False))
        if not resp.ok:
            info = resp.data if isinstance(resp.data, dict) else {}
            raise ConfigError(
                f"贡献写入被拒绝（{info.get('code') or '?'}）："
                f"{info.get('message') or resp.data}"
                f"；确需写入请在 plugin.json 的 uri_permissions 里声明 {uri}")
        view = resp.data if isinstance(resp.data, dict) else {}
        _log.info("脚本 %s 追加贡献：%s %s%s", self._ident.qualified, kind,
                  ident_obj, "（覆盖）" if view.get("replaced") else "")
        return view

    # ------------------------------------------------------------------ #
    # fail-closed
    # ------------------------------------------------------------------ #

    def __getattr__(self, name: str) -> Any:
        raise AttributeError(
            f"脚本上下文不提供 {name!r}：脚本请经 ctx.uri 访问资源、"
            f"经 ctx.contribute 追加本地贡献（core 层对象不下发）")

    def __setattr__(self, name: str, value: Any) -> None:
        if name not in ScriptContext.__slots__:
            raise AttributeError(
                f"脚本上下文不提供 {name!r}：脚本请经 ctx.uri 访问资源、"
                f"经 ctx.contribute 追加本地贡献（core 层对象不下发）")
        object.__setattr__(self, name, value)

    def __repr__(self) -> str:
        return f"ScriptContext({self._ident.qualified})"


def derive_script_token(root: Optional["TokenLike"], plugin_ns: str,
                        script: PluginScript, *,
                        ttl: float = SCRIPT_TOKEN_TTL) -> Optional["TokenLike"]:
    """由 ROOT 派生脚本用的**最小权限** token（EPHEMERAL + 有限 TTL）。

    形态对标 ``resource/origins.py::_derive_export_token``：

    - 权限 = ``ScriptManifest.resolve_uri_permissions(ns, name)``，再过一遍
      ``granted_subset`` 收敛（父为 ROOT 时通常是无操作，但"派生不得放大"要
      由这条说了算，不能靠父恰好很大）；
    - 前缀 ``script/<ns>``：按插件分区，便于整区吊销；
    - TTL 夹紧到父 token 的剩余寿命（留 1 秒余量，避免毫秒级推进越界）。

    ``root`` 缺失 / 父已过期或不可识别 → ``None``：调用方据此 fail-closed 报错，
    不降级放行。
    """
    if root is None:
        return None
    if ttl <= 0:
        raise ValueError(f"脚本 token 的 TTL 必须为正数：{ttl!r}")

    from ..security import TokenKind

    sec = Session.current().security
    info = sec.lookup(root)
    if info is None:
        _log.warning("ROOT token 不可识别 / 已过期，拒绝派生脚本 token")
        return None

    wanted = script.manifest.resolve_uri_permissions(plugin_ns,
                                                     script.manifest.id)
    grants = sec.granted_subset(root, wanted)
    lost = [p for p in wanted if p not in grants]
    if lost:
        _log.warning("脚本 %s:%s 的权限声明超出调用者授权，已收窄：%s",
                     plugin_ns, script.manifest.id, lost)

    if info.expires_at > 0:
        remain = info.expires_at - time.time() - 1.0
        if remain <= 0:
            _log.warning("ROOT token 只剩不到 1 秒，拒绝派生脚本 token")
            return None
        ttl = min(ttl, remain)

    return sec.derive(root, grants, kind=TokenKind.EPHEMERAL,
                      prefix=f"script/{plugin_ns}", ttl=ttl,
                      note=f"script:{plugin_ns}:{script.manifest.id}")


__all__ = ["SCRIPT_TOKEN_TTL", "ScriptManifest", "PluginScript",
           "ScriptContext", "derive_script_token"]
