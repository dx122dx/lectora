# -*- coding: utf-8 -*-
"""配置值校验：Web 权限组与内置默认组。"""
from __future__ import annotations

from typing import Any

from .contracts import AuthGroupSpec
from .errors import ConfigAdaptFallback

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
    """校验并归一 ``server.auth.groups``；非法即 ``ConfigAdaptFallback``。

    - 组名（键）即 id，保持配置顺序（dict 有序），前端按此顺序渲染；
    - ``label`` 非空；``permission`` 是非空字符串数组（通配符原文保留）；
    - ``type`` 必须是 required / default / optional 之一。
    """
    if not isinstance(raw, dict) or not raw:
        raise ConfigAdaptFallback(
            "必须是非空对象："
            '{"<组名>": {"label": "...", "permission": ["..."], '
            '"type": "required|default|optional"}}')
    from ...typecheck import check_meta

    out: dict[str, AuthGroupSpec] = {}
    for gid, spec in raw.items():
        where = str(gid)
        if not isinstance(spec, dict):
            raise ConfigAdaptFallback(f"{where} 必须是对象")
        check_meta(spec, AuthGroupSpec, where=where)
        label = str(spec.get("label") or "").strip()
        if not label:
            raise ConfigAdaptFallback(f"{where}.label 不能为空")
        perms = spec.get("permission")
        if (not isinstance(perms, list) or not perms
                or not all(isinstance(p, str) and p.strip() for p in perms)):
            raise ConfigAdaptFallback(f"{where}.permission 必须是非空字符串数组")
        gtype = str(spec.get("type") or "").strip()
        if gtype not in AUTH_GROUP_TYPES:
            raise ConfigAdaptFallback(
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
# 契约：入参是适配后的值；返回替换值（可做归一），非法抛 ConfigAdaptFallback
# （装配层据此告警 + 回落）。理由文本**不含键名**——键名由装配循环统一加前缀
# （"{id} 无效：…"）。

def type_mode_value(value: Any) -> Any:
    """校验类型检查模式；合法即原样返回（值仍以字符串保存）。"""
    from ...typecheck import Mode

    try:
        Mode.parse(value)
    except ValueError as e:
        raise ConfigAdaptFallback(str(e)) from e
    return value


def proxied_tree_value(value: Any) -> Any:
    """校验 ``server.debug.proxied`` 的属性树。

    每个节点的值只能是：对象（子节点规则）、字符串（从该对象这个属性取名称
    数组，常用 ``__all__``）、字符串数组（直接列名）。空对象不接受——它既不是
    子树也不是名单，只会让人以为「到这里为止」，而终点的表达方式是把名字写进
    上一层的名单。
    """
    if not isinstance(value, dict):
        raise ConfigAdaptFallback(
            f"必须是对象，得到 {type(value).__name__}")
    for name, rule in value.items():
        _check_proxied_node(str(name), rule)
    return value


def module_tree_value(value: Any) -> Any:
    """校验 ``plugin.sandbox.proxied`` 的模块树。

    与 :func:`proxied_tree_value` 的区别是多了 ``true``（整模块放行）：
    ``math`` / ``re`` 这类纯计算模块没有 ``__all__``，逐名列举没有意义。
    """
    if not isinstance(value, dict):
        raise ConfigAdaptFallback(
            f"必须是对象，得到 {type(value).__name__}")
    for name, rule in value.items():
        if not isinstance(name, str) or not name.isidentifier():
            raise ConfigAdaptFallback(f"{name!r} 不是合法的模块名")
        _check_module_rule(str(name), rule)
    return value


def _check_module_rule(where: str, rule: Any) -> None:
    if rule is True:
        return
    if isinstance(rule, dict):
        if not rule:
            raise ConfigAdaptFallback(
                f"{where} 不能是空对象：写 true 表示整模块放行，"
                f"或列出子模块 / 属性名")
        for name, sub in rule.items():
            if not isinstance(name, str) or not name.isidentifier():
                raise ConfigAdaptFallback(f"{where} 下的 {name!r} 不是合法名字")
            _check_module_rule(f"{where}.{name}", sub)
        return
    if isinstance(rule, str):
        if not rule.isidentifier():
            raise ConfigAdaptFallback(
                f"{where} 的名称来源必须是属性名，得到 {rule!r}")
        return
    if isinstance(rule, list):
        if not rule:
            raise ConfigAdaptFallback(f"{where} 不能是空数组")
        for item in rule:
            if not isinstance(item, str) or not item.isidentifier():
                raise ConfigAdaptFallback(f"{where} 里的 {item!r} 不是合法名字")
        return
    raise ConfigAdaptFallback(
        f"{where} 必须是 true / 对象 / 属性名字符串 / 名字数组，"
        f"得到 {type(rule).__name__}")


def _check_proxied_node(where: str, rule: Any) -> None:
    if isinstance(rule, dict):
        if not rule:
            raise ConfigAdaptFallback(
                f"{where} 不能是空对象：请列出属性名，"
                f"或用字符串 / 数组给出名称来源")
        for name, sub in rule.items():
            if not isinstance(name, str) or not name.isidentifier():
                raise ConfigAdaptFallback(f"{where} 下的 {name!r} 不是属性名")
            _check_proxied_node(f"{where}.{name}", sub)
        return
    if isinstance(rule, str):
        if not rule.isidentifier():
            raise ConfigAdaptFallback(
                f"{where} 的名称来源必须是不含点号的属性名，得到 {rule!r}")
        return
    if isinstance(rule, list):
        if not rule:
            raise ConfigAdaptFallback(f"{where} 不能是空数组")
        for item in rule:
            if not isinstance(item, str) or not item.isidentifier():
                raise ConfigAdaptFallback(
                    f"{where} 里的 {item!r} 不是属性名")
        return
    raise ConfigAdaptFallback(
        f"{where} 必须是对象 / 字符串 / 字符串数组，"
        f"得到 {type(rule).__name__}")


__all__ = [
    "AUTH_GROUP_TYPES", "ASKING_CODE_MAX_LEN", "DEFAULT_AUTH_GROUPS",
    "module_tree_value", "normalize_auth_groups", "proxied_tree_value",
    "type_mode_value",
]
