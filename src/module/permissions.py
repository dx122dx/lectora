# -*- coding: utf-8 -*-
"""URI 权限声明的占位符替换（``{ns}`` / ``{name}``）——**唯一实现**。

模块（``ModuleManifest.uri_permissions``）与插件脚本（``ScriptManifest``）共用
这套语义：声明里可以写 ``get://assets/sources/{ns}:{name}/**`` 这类带占位符的
模式，派生 token 前按当前源 / 脚本的命名空间与名字替换。

为什么抽出来：同一段逻辑原先只有 :meth:`ModuleManifest.resolve_uri_permissions`
一份，脚本模型再抄一遍就会分叉（例如 ``{name}`` 为空时的丢弃规则）—— 而这是
**权限**相关的语义，两处不一致等于两套授权口径。
"""
from __future__ import annotations

from typing import Iterable

from ..core.identifier import BUILTIN_NAMESPACE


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


__all__ = ["resolve_placeholders"]
