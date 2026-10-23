# -*- coding: utf-8 -*-
"""配置值校验：Web 权限组与内置默认组。"""
from __future__ import annotations

from typing import Any, Callable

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
    "load": {
        "label": "查询占位符章节的加载状态",
        "permission": ["get://task/item/placeholder/**"],
        "type": "default",
    },
    "export": {
        "label": "创建并查询导出任务（产物写 tasks/product/）",
        "permission": ["get://task/new/export/**",
                       "get://task/item/export/**"],
        "type": "default",
    },
}


def normalize_auth_groups(raw: Any) -> dict[str, AuthGroupSpec]:
    """校验并归一 ``server.auth.groups``；非法即 ``ValueError``（早失败）。

    - 组名（键）即 id，保持配置顺序（dict 有序），前端按此顺序渲染；
    - ``label`` 非空；``permission`` 是非空字符串数组（通配符原文保留）；
    - ``type`` 必须是 required / default / optional 之一。
    """
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            "必须是非空对象："
            '{"<组名>": {"label": "...", "permission": ["..."], '
            '"type": "required|default|optional"}}')
    from ...typecheck import check_meta

    out: dict[str, AuthGroupSpec] = {}
    for gid, spec in raw.items():
        where = str(gid)
        if not isinstance(spec, dict):
            raise ValueError(f"{where} 必须是对象")
        check_meta(spec, AuthGroupSpec, where=where)
        label = str(spec.get("label") or "").strip()
        if not label:
            raise ValueError(f"{where}.label 不能为空")
        perms = spec.get("permission")
        if (not isinstance(perms, list) or not perms
                or not all(isinstance(p, str) and p.strip() for p in perms)):
            raise ValueError(f"{where}.permission 必须是非空字符串数组")
        gtype = str(spec.get("type") or "").strip()
        if gtype not in AUTH_GROUP_TYPES:
            raise ValueError(
                f"{where}.type 必须是 {'/'.join(AUTH_GROUP_TYPES)} 之一")
        out[str(gid)] = {
            "label": label,
            "permission": [p.strip() for p in perms],
            "type": gtype,
        }
    return out


# =========================================================================== #
# 字段级 validator（Field.validator）
# =========================================================================== #
#
# 契约：入参是适配后的值；返回替换值（可做归一），非法抛 ValueError。
# 理由文本**不含键名**——键名由装配循环统一加前缀（"{id} 无效：…"）。

def non_negative(reason: str) -> Callable[[Any], Any]:
    """非负校验器：0 是各字段的「关闭 / 不限」语义，负数一律拒绝。"""
    def check(value: Any) -> Any:
        if value < 0:
            raise ValueError(f"不能为负（{reason}）")
        return value

    return check


def clamp_min_zero(value: Any) -> Any:
    """把负值钳到 0（cookie 天数没有负数语义，静默归一即可）。"""
    return max(0, value)


def asking_code_length(value: Any) -> Any:
    """核对码位数：0 = 不使用，正数 = 位数；负数 / 超上限拒绝。"""
    if value < 0:
        raise ValueError("不能为负（0 = 不使用核对码，正数 = 核对码位数）")
    if value > ASKING_CODE_MAX_LEN:
        raise ValueError(
            f"过大（上限 {ASKING_CODE_MAX_LEN} 位）：核对码要人工手敲，"
            "这个位数不切实际")
    return value


def type_mode_value(value: Any) -> Any:
    """校验类型检查模式；合法即原样返回（值仍以字符串保存）。"""
    from ...typecheck import Mode

    Mode.parse(value)
    return value


__all__ = [
    "AUTH_GROUP_TYPES", "ASKING_CODE_MAX_LEN", "DEFAULT_AUTH_GROUPS",
    "normalize_auth_groups",
    "asking_code_length", "clamp_min_zero", "non_negative", "type_mode_value",
]
