# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""导出文件名 / 分组标题命名工具，以及导出常量。"""
from __future__ import annotations

from lectora.components.content.library import ChainNode, Library
from lectora.typecheck import FreeDict
from lectora.utils.paths import DANGEROUS_FILENAME_CHARS

DEFAULT_CONFIG = "exportConfig.json"


def total_items(groups: list[FreeDict]) -> int:
    """统计所有分组的 items 数量之和。"""
    return sum(len(g["items"]) for g in groups)


def safe_name(s: str) -> str:
    """清洗字符串以用作文件名（保留中英文、数字与少量符号）。

    危险字符（``lectora.utils.paths.DANGEROUS_FILENAME_CHARS``）一律换成 ``_``，
    而不是删掉：删掉会让 ``a:b`` 与 ``ab`` 变成同一个名字。
    """
    keep: list[str] = []
    for ch in s:
        if ch.isalnum() or ch in " -_（）()【】「」·":
            keep.append(ch)
        elif ch in DANGEROUS_FILENAME_CHARS:
            keep.append("_")
    name = "".join(keep).strip(" .")
    return name or "导出"


def chain_label(chain: list[ChainNode], sep: str = " · ") -> str:
    """把目录链拼成可读标题，用于页眉。"""
    titles = [str(c["title"] or c["name"]) for c in chain]
    titles = [t for t in titles if t]
    return sep.join(titles) if titles else ""


def _trim_to_volume(chain: list[ChainNode]) -> list[ChainNode]:
    """从末尾去掉非卷节点（章节 / 单篇）。"""
    out = list(chain)
    while out and not out[-1]["is_volume"]:
        out.pop()
    return out


def dir_name(lib: Library, path: str) -> str:
    """取某路径的"卷级"显示名（去掉根节点与末尾章节）。"""
    chain = _trim_to_volume(lib.dir_chain(path))
    sub = chain[1:] if len(chain) > 1 else chain
    if sub:
        return chain_label(sub, " ")
    return chain[0]["title"] if chain else ""


def join_chains(chains: list[list[ChainNode]]) -> list[ChainNode]:
    """多条目录链的公共前缀（连续相同才算公共）。"""
    common: list[ChainNode] = []
    for level in zip(*chains):
        keys = {(c["name"], c["title"]) for c in level}
        if len(keys) != 1:
            break
        common.append(level[0])
    return common


__all__ = [
    "DEFAULT_CONFIG", "total_items",
    "safe_name", "chain_label", "dir_name", "join_chains",
]