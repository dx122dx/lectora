# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""配置值校验：Web 权限组与内置默认组。"""
from __future__ import annotations

from typing import Any

from lectora.utils.config import AdaptFallback

from .contracts import AuthGroupSpec

AUTH_GROUP_TYPES = ("required", "default", "optional")
"""权限组的勾选语义：required 必选 / default 默认勾选 / optional 默认不勾。"""

ASKING_CODE_MAX_LEN = 64
"""人工核对码位数上限（``server.auth.asking-code.length``）。

核对码要人工手敲比对，位数本就不可能很长；离谱的值还会让前端按位数分配
内存（例如 1145141919810 会让 `new Uint8Array(n)` 直接抛 RangeError，
表现为「授权面板打开但权限组空白」）。配置层直接拒绝，服务端与前端各自
再兜一道。"""


# 内置默认组（config.json 未定义 server.auth.groups 时使用；定义了则整体覆盖）。
DEFAULT_AUTH_GROUPS: dict[str, AuthGroupSpec] = {
    # 基本管理组：查看 / 测试 / 撤销**自己**的 token（`@self` 模式天然锁死
    # 到调用者自身，拿不到别人的 token）。required = 任何授权都包含。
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
        # 源更新子 token 由创建者身份派生，父 token 必须覆盖源运行期写入区
        # （sources / plugins / modules / cache），否则写入会被裁成未授权。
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


def normalize_auth_groups(raw: Any) -> dict[str, AuthGroupSpec]:
    """校验并归一 ``server.auth.groups``；非法即 ``AdaptFallback``。

    - 组名（键）即 id，保持配置顺序（dict 有序），前端按此顺序渲染；
    - ``label`` 非空；``permission`` 是非空字符串数组（通配符原文保留）；
    - ``type`` 必须是 required / default / optional 之一。
    """
    if not isinstance(raw, dict) or not raw:
        raise AdaptFallback(
            "必须是非空对象："
            '{"<组名>": {"label": "...", "permission": ["..."], '
            '"type": "required|default|optional"}}')
    from lectora.typecheck import check_meta

    out: dict[str, AuthGroupSpec] = {}
    for gid, spec in raw.items():
        where = str(gid)
        if not isinstance(spec, dict):
            raise AdaptFallback(f"{where} 必须是对象")
        check_meta(spec, AuthGroupSpec, where=where)
        label = str(spec.get("label") or "").strip()
        if not label:
            raise AdaptFallback(f"{where}.label 不能为空")
        perms = spec.get("permission")
        if (not isinstance(perms, list) or not perms
                or not all(isinstance(p, str) and p.strip() for p in perms)):
            raise AdaptFallback(f"{where}.permission 必须是非空字符串数组")
        gtype = str(spec.get("type") or "").strip()
        if gtype not in AUTH_GROUP_TYPES:
            raise AdaptFallback(
                f"{where}.type 必须是 {'/'.join(AUTH_GROUP_TYPES)} 之一")
        out[str(gid)] = {
            "label": label,
            "permission": [p.strip() for p in perms],
            "type": gtype,
        }
    return out


__all__ = [
    "AUTH_GROUP_TYPES", "ASKING_CODE_MAX_LEN", "DEFAULT_AUTH_GROUPS",
    "normalize_auth_groups",
]
