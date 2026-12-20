# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""URI 权限声明的公共语义：占位符替换 + 通配符编译 + 写侧范围判定。

模块（``ModuleManifest.uri_permissions``）与插件脚本（``ScriptManifest``）共用
这套语义：声明里可以写 ``get://assets/sources/{ns}:{name}/**`` 这类带占位符的
模式，派生 token 前按当前源 / 脚本的命名空间与名字替换。

通配符语义（与 ``SecurityManager.check`` 同一套，唯一实现在这里）：
``*`` 不跨 ``/``，``**`` 跨 ``/``，``?`` 单个非 ``/`` 字符；整串 fullmatch。
"""
from __future__ import annotations

import functools
import re
from typing import Iterable

from lectora.utils.identifier import BUILTIN_NAMESPACE

_READ_ONLY_LAYERS = frozenset({"all", "static"})
_READ_ONLY_VERBS = frozenset({"list", "info"})


def resolve_placeholders(patterns: Iterable[str], ns: str = "",
                         name: str = "") -> tuple[str, ...]:
    """把 ``{ns}`` / ``{name}`` 换成实际值；替换不出来的声明**丢弃**。

    - 模式里含 ``{name}`` 而 ``name`` 为空 → 丢弃（没有身份的授权模式没有意义）；
    - ``ns`` 为空 → 按内置命名空间补（与 ``Identifier`` 的裸名口径一致）；
    - 替换本身失败（非法占位符 / 单个 ``{``）→ 丢弃，不抛错 —— 声明来自插件，
      坏一条不该让整条流水线起不来。
    """
    out: list[str] = []
    for p in patterns:
        if "{name}" in p and not (name or "").strip():
            continue
        try:
            out.append(p.format(ns=(ns or BUILTIN_NAMESPACE).strip()
                                or BUILTIN_NAMESPACE,
                                name=(name or "").strip()))
        except (KeyError, IndexError, ValueError):
            continue
    return tuple(x for x in out if x)


def _glob_body(pattern: str) -> str:
    """通配符模式 → 正则体：``**`` 跨 ``/``；``*`` / ``?`` 不跨。"""
    out: list[str] = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


@functools.lru_cache(maxsize=4096)
def glob_regex(pattern: str) -> "re.Pattern[str]":
    """模式 → 编译后的正则（LRU 缓存，上界防 token/URI 侧输入撑爆）。"""
    return re.compile(_glob_body(pattern))


def _segment_matches(pattern: str, value: str) -> bool:
    """单段模式是否能匹配给定的**一段**字面值。

    段内出现 ``**`` 时它可跨 ``/``，无法按单段比较 —— 直接视为可能匹配。
    """
    if "**" in pattern:
        return True
    return glob_regex(pattern).fullmatch(value) is not None


def contribution_write_unsafe(pattern: str, ns: str) -> bool:
    """该模式是否可能授予「``ns`` 之外」的 contribution 写权限。

    写 URI 固定为 ``get://contribution/dynamic/{new,remove}/<kind>/<ns>/<bare>``。
    判定是**保守**的：证明不了命名空间段固定在 ``ns`` 上就返回 ``True``，
    调用方据此丢弃这条声明（fail-closed）。

    只读形态（``all`` / ``static`` 层、``dynamic`` 的 ``list`` / ``info`` 动词）
    不涉及写，永远安全。否定模式只收紧权限，也永远安全。
    """
    if pattern.startswith("!"):
        return False

    runner, sep, rest = pattern.partition("://")
    if not sep:
        # 没有 ``://`` 的模式只能用通配符凑出完整 URI（如 ``**``）
        return "*" in pattern or "?" in pattern
    if not ("*" in runner or "?" in runner) and runner != "get":
        return False                      # runner 固定且不是 get

    origin, _, path = rest.partition("/")
    if not _segment_matches(origin, "contribution"):
        return False                      # origin 段不可能命中 contribution
    if origin != "contribution":
        return True                       # origin 含通配 → 段位置不可证

    parts = path.split("/") if path else []
    if parts and parts[0] in _READ_ONLY_LAYERS:
        return False                      # 只读层
    if len(parts) > 1 and parts[1] in _READ_ONLY_VERBS \
            and "**" not in "/".join(parts[:2]):
        return False                      # 只读动词，且位置固定
    if len(parts) <= 3:
        # 不足 4 段（layer/verb/kind/ns）：没有 ** 时匹配不到写 URI
        return any("**" in p for p in parts)
    if any("**" in p for p in parts[:4]):
        return True                       # ns 之前的段可跨 → 位置不可证
    return parts[3] != ns                 # ns 段必须恰好是本脚本的命名空间


__all__ = [
    "resolve_placeholders", "glob_regex", "contribution_write_unsafe",
]
