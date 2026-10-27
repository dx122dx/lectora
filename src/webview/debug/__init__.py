# -*- coding: utf-8 -*-
"""浏览器内调试控制台：``/debug`` 页面 + ``/debug/api/*`` 端点。

默认关闭。关闭时整棵 ``/debug`` 子树与普通未知路径一样返回 404——不暴露
端点存在性；开启时也只允许持有有效浏览器 token 的调用者建立会话。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ...core.console import get_logger
from ...core.session import Session

if TYPE_CHECKING:
    from ..server import ExportHandler

# 独立 logger：便于用 `--log-level webview.debug=DEBUG` 单独放大执行日志。
log = get_logger("webview.debug")


@dataclass(frozen=True)
class DebugSettings:
    enabled: bool = False
    session_ttl: int = 1800
    max_sessions: int = 8
    max_output: int = 20000
    exec_timeout: float = 10.0
    # ``src`` 代理的可达名单（树形 JSON，见 proxy.py）。
    proxied: dict[str, Any] = field(default_factory=dict)


def settings() -> DebugSettings:
    """读当前 Session 的 ``server.debug`` 快照；未安装 / 缺段 → 关闭。"""
    session = Session.maybe_current()
    if session is None:
        return DebugSettings()
    node = getattr(getattr(session.config.snapshot, "server", None),
                   "debug", None)
    if node is None:
        return DebugSettings()
    return DebugSettings(
        enabled=bool(node.enabled),
        session_ttl=max(0, int(node.session_ttl)),
        max_sessions=max(1, int(node.max_sessions)),
        max_output=max(0, int(node.max_output)),
        exec_timeout=max(0.0, float(node.exec_timeout)),
        proxied=dict(node.proxied or {}),
    )


def debug_enabled() -> bool:
    return settings().enabled


def handle(h: "ExportHandler", method: str) -> None:
    """``/debug`` 子树的唯一入口（由 ``ExportHandler`` 分派）。"""
    if not debug_enabled():
        h._err("Not Found", 404)
        return
    from .routes import handle as _handle
    _handle(h, method)


__all__ = ["DebugSettings", "debug_enabled", "settings", "handle", "log"]
