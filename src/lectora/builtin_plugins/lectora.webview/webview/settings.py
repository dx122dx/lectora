# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""webview 宿主插件配置：默认值、归一与浏览器授权默认权限组。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from lectora.components.config import ConfigError
from lectora.components.plugin.component import PluginViewComponent
from lectora.typecheck import FreeDict

PLUGIN_ID = "lectora.webview"
ASKING_CODE_MAX_LEN = 64

DEFAULT_AUTH_GROUPS: dict[str, dict[str, Any]] = {
    "manage": {
        "label": "授权管理",
        "permission": ["get://security/tokens/*/@self"],
        "type": "required",
    },
    "content": {
        "label": "阅读正文与目录",
        "permission": ["get://content/**", "library://content/**"],
        "type": "default",
    },
    "assets": {
        "label": "读取图片等资源（assets/）",
        "permission": ["get://assets/**", "url-bases://assets/**"],
        "type": "default",
    },
    "config": {
        "label": "读取运行配置（导出格式等）",
        "permission": ["get://config/**", "get://contribution/all/**",
                       "get://fonts/**"],
        "type": "default",
    },
    "task-view": {
        "label": "查看任务列表、详情与产物",
        "permission": ["get://task/list**", "get://task/types**",
                       "get://task/item/**"],
        "type": "default",
    },
    "task-manage": {
        "label": "取消与删除任务",
        "permission": ["get://task/cancel/**", "get://task/delete/**"],
        "type": "default",
    },
    "task-new-export": {
        "label": "创建导出任务",
        "permission": ["get://task/type/export/schema**",
                       "get://task/create/export**"],
        "type": "default",
    },
    "task-new-update": {
        "label": "创建数据源更新任务（会触网 / 写盘）",
        "permission": [
            "get://task/type/update/schema**",
            "get://task/create/update**",
            "get://assets/**",
            "get://content/**",
            "open://assets/cache/**",
            "json://assets/sources/**",
            "open://assets/sources/**",
            "json://assets/plugins/**",
            "open://assets/plugins/**",
            "json://assets/modules/**",
            "open://assets/modules/**",
        ],
        "type": "optional",
    },
}


@dataclass(frozen=True)
class AuthSettings:
    token_ttl: float
    token_max_ttl: float
    cookie_days: int
    asking_code_length: int
    asking_code_shown: bool
    groups: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class WebviewSettings:
    host: str
    port: int
    output_dir: str
    auth: AuthSettings


def _as_dict(value: Any, where: str) -> FreeDict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{where} 必须是对象")
    return value


def _number(value: Any, default: float, where: str, *,
            lo: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ConfigError(f"{where} 必须是非负数字")
    try:
        n = float(value)
    except (TypeError, ValueError) as e:
        raise ConfigError(f"{where} 必须是非负数字") from e
    if n < lo:
        raise ConfigError(f"{where} 不能小于 {lo:g}")
    return n


def _integer(value: Any, default: int, where: str, *,
             lo: int = 0, hi: Optional[int] = None) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ConfigError(f"{where} 必须是整数")
    try:
        n = int(value)
    except (TypeError, ValueError) as e:
        raise ConfigError(f"{where} 必须是整数") from e
    if n < lo or (hi is not None and n > hi):
        raise ConfigError(f"{where} 超出范围")
    return n


def _bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _groups(raw: Any, where: str) -> dict[str, dict[str, Any]]:
    if raw is None:
        return {k: {"label": v["label"],
                    "permission": list(v["permission"]),
                    "type": v["type"]}
                for k, v in DEFAULT_AUTH_GROUPS.items()}
    if not isinstance(raw, dict) or not raw:
        raise ConfigError(f"{where} 必须是非空对象")
    out: dict[str, dict[str, Any]] = {}
    for gid, spec in raw.items():
        gwhere = f"{where}.{gid}"
        if not isinstance(spec, dict):
            raise ConfigError(f"{gwhere} 必须是对象")
        label = str(spec.get("label") or "").strip()
        perms = spec.get("permission")
        gtype = str(spec.get("type") or "").strip()
        if not label:
            raise ConfigError(f"{gwhere}.label 不能为空")
        if (not isinstance(perms, list) or not perms
                or not all(isinstance(p, str) and p.strip() for p in perms)):
            raise ConfigError(f"{gwhere}.permission 必须是非空字符串数组")
        if gtype not in ("required", "default", "optional"):
            raise ConfigError(f"{gwhere}.type 必须是 required/default/optional")
        out[str(gid)] = {
            "label": label,
            "permission": [p.strip() for p in perms],
            "type": gtype,
        }
    return out


def parse_settings(raw: Any) -> WebviewSettings:
    data = _as_dict(raw, "webview 配置")
    host = str(data.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    port = _integer(data.get("port"), 8000, "port", lo=1, hi=65535)
    output_dir = str(data.get("output_dir") or "").strip()
    auth_raw = _as_dict(data.get("auth"), "auth")
    total_ttl = _number(auth_raw.get("token_ttl", 86400), 86400.0,
                        "auth.token_ttl")
    max_ttl = _number(auth_raw.get("token_max_ttl", 2592000), 2592000.0,
                      "auth.token_max_ttl")
    if total_ttl > 0 and max_ttl > 0 and max_ttl < total_ttl:
        raise ConfigError(
            "auth.token_max_ttl 不能小于 auth.token_ttl（会截短单次有效期）")
    cookie_days = _integer(auth_raw.get("cookie_days", 30), 30,
                           "auth.cookie_days")
    asking = _as_dict(auth_raw.get("asking_code"),
                      "auth.asking_code")
    code_len = _integer(asking.get("length", 6), 6,
                        "auth.asking_code.length", lo=0,
                        hi=ASKING_CODE_MAX_LEN)
    shown = _bool(asking.get("shown_in_console"), True)
    groups = _groups(auth_raw.get("groups"), "auth.groups")
    return WebviewSettings(
        host=host, port=port, output_dir=output_dir,
        auth=AuthSettings(
            token_ttl=total_ttl, token_max_ttl=max_ttl,
            cookie_days=cookie_days, asking_code_length=code_len,
            asking_code_shown=shown, groups=groups,
        ),
    )


def load_settings(session: Any) -> WebviewSettings:
    view = session.get[PluginViewComponent]()
    raw = view.settings.load(PLUGIN_ID)
    return parse_settings(raw)


__all__ = [
    "ASKING_CODE_MAX_LEN", "AuthSettings", "DEFAULT_AUTH_GROUPS",
    "PLUGIN_ID", "WebviewSettings", "load_settings", "parse_settings",
]
