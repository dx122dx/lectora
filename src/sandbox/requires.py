# -*- coding: utf-8 -*-
"""插件申请的模块树：并集合并与 ``src.*`` 锁定。

生效名单由两份来源合成：用户的 ``sandbox.proxied`` 与插件的
``plugin.json`` 里的 ``sandbox.requires``。合并取**并集**——名字数组相加、
子树递归合并；两份来源写法对不上（名称来源不同、子树 vs 名字数组）时直接
报错，不猜、不放宽。插件多带来的名字记进 ``notes``，信任确认里给用户看。

``src.*`` 是例外：那是宿主 API，插件只能申请默认名单里**已经存在**的节点，
不能靠申请把宿主内部对象变成公开接口。
"""
from __future__ import annotations

import copy
from typing import Any, Mapping

from .defaults import DEFAULT_MODULES
from .imports import freeze


def merge_trees(base: Mapping[str, Any] | None,
                extra: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """按并集合并两份模块树，返回 ``(树, 放宽说明)``。

    合并结果一定仍可交给 :func:`~src.sandbox.imports.freeze`——非法值不从
    这里"修掉"，而是在末尾原样暴露。
    """
    notes: list[str] = []
    merged = _merge(dict(base or {}), dict(extra or {}), "", notes)
    freeze(merged)
    return merged, notes


def _merge(user_tree: Mapping[str, Any], plugin_tree: Mapping[str, Any],
           where: str, notes: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in user_tree:
        if key in plugin_tree:
            path = f"{where}.{key}" if where else str(key)
            out[key] = _merge_node(user_tree[key], plugin_tree[key], path, notes)
        else:
            out[key] = copy.deepcopy(user_tree[key])
    for key in plugin_tree:
        if key not in user_tree:
            out[key] = copy.deepcopy(plugin_tree[key])
    return out


def _merge_node(user: Any, plugin: Any, path: str, notes: list[str]) -> Any:
    if isinstance(user, Mapping) and isinstance(plugin, Mapping):
        return _merge(user, plugin, path, notes)
    if isinstance(user, (list, tuple)) and isinstance(plugin, (list, tuple)):
        extra = [str(name) for name in plugin if name not in user]
        if extra:
            notes.append(f"{path}：插件申请追加名字 {'、'.join(extra)}，已并集放行")
        return list(dict.fromkeys(
            [str(name) for name in user] + [str(name) for name in plugin]))
    if isinstance(user, str) and isinstance(plugin, str) and user == plugin:
        return user
    raise ValueError(
        f"{path}：用户配置是{_shape(user)}、插件申请是{_shape(plugin)}，"
        f"两种写法无法并集，请把其中一侧改成名字数组")


def _shape(value: Any) -> str:
    if isinstance(value, Mapping):
        return "子模块树"
    if isinstance(value, str):
        return f"名称来源 {value!r}"
    if isinstance(value, (list, tuple)):
        return "名字数组"
    return repr(value)


def check_src_lock(requires: Mapping[str, Any] | None) -> None:
    """``requires["src"]`` 只能是默认名单的**结构子集**；违规抛 ``ValueError``。

    ``src`` 是宿主 API 面：能申请的必须已经是公开的安全子集，否则插件只要
    写一行 ``"src": true`` 就拿到了宿主的整个内部对象图。
    """
    node = (requires or {}).get("src")
    if node is None:
        return
    _lock_src(node, DEFAULT_MODULES["src"], "src")


def _lock_src(asked: Any, allowed: Any, where: str) -> None:
    if isinstance(asked, Mapping):
        if not isinstance(allowed, Mapping):
            raise ValueError(f"{where} 在默认名单里不是子树，不能申请子节点")
        for key, sub in asked.items():
            if key not in allowed:
                raise ValueError(
                    f"{where}.{key} 不在默认名单里，插件不能新增宿主 API")
            _lock_src(sub, allowed[key], f"{where}.{key}")
        return
    if isinstance(asked, str):
        if isinstance(allowed, str) and asked == allowed:
            return
        raise ValueError(
            f"{where} 只能沿用默认名单的写法 {allowed!r}，不能改写")
    if isinstance(asked, (list, tuple)):
        if not isinstance(allowed, (list, tuple)):
            raise ValueError(f"{where} 在默认名单里不是名字数组，不能追加名字")
        extra = [str(name) for name in asked if name not in allowed]
        if extra:
            raise ValueError(
                f"{where} 不能追加名字：{'、'.join(extra)} 不在默认名单里")
        return
    raise ValueError(f"{where} 的取值非法：{asked!r}")


def render_tree(tree: Mapping[str, Any] | None) -> list[str]:
    """把模块树渲染成缩进文本行（无颜色，供终端与信任确认共用）。"""
    lines: list[str] = []
    _render(tree or {}, 0, lines)
    return lines


def _render(node: Mapping[str, Any], depth: int, lines: list[str]) -> None:
    pad = "  " * depth
    for key, value in node.items():
        if isinstance(value, Mapping):
            lines.append(f"{pad}{key}:")
            _render(value, depth + 1, lines)
        else:
            lines.append(f"{pad}{key}: {_leaf(value)}")


def _leaf(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(str(name) for name in value) + "]"
    return str(value)


__all__ = ["check_src_lock", "merge_trees", "render_tree"]
