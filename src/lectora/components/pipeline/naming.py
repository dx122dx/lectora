# -*- coding: utf-8 -*-
"""导出文件名 / 分组标题命名工具，以及导出常量。"""
from __future__ import annotations

from lectora.components.content.library import ChainNode, Library
from lectora.utils.paths import DANGEROUS_FILENAME_CHARS

DEFAULT_CONFIG = "exportConfig.json"


def total_items(groups: list[dict]) -> int:
    """统计所有分组的 items 数量之和。"""
    return sum(len(g["items"]) for g in groups)


def safe_name(s: str) -> str:
    """清洗字符串以用作文件名（保留中英文、数字与少量符号）。

    危险字符（``core.util.paths.DANGEROUS_FILENAME_CHARS``）一律换成 ``_``，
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
    titles = [str(c.get("title", "") or c.get("name", "")) for c in chain]
    titles = [t for t in titles if t]
    return sep.join(titles) if titles else ""


def _trim_to_volume(chain: list[ChainNode]) -> list[ChainNode]:
    """从末尾去掉非卷节点（章节 / 单篇）。"""
    out = list(chain)
    while out and not out[-1].get("is_volume"):
        out.pop()
    return out


def _dir_name(lib: Library, path: str) -> str:
    """取某路径的"卷级"显示名（去掉根节点与末尾章节）。"""
    chain = _trim_to_volume(lib.dir_chain(path))
    sub = chain[1:] if len(chain) > 1 else chain
    if sub:
        return chain_label(sub, " ")
    return chain[0].get("title", "") if chain else ""


def auto_name(lib: Library, targets: list[dict], mds: list[dict]) -> str:
    """根据目标自动生成输出文件名（不含扩展名）。"""
    dir_t = [t for t in targets if t.get("kind") == "dir"]
    md_t = [t for t in targets if t.get("kind") == "md"]

    if len(dir_t) == 1 and not md_t:
        return _dir_name(lib, str(dir_t[0].get("path", "")))

    if not dir_t and len(mds) == 1:
        c = lib.get_md(mds[0]["path"])
        dir_name = _dir_name(lib, mds[0]["path"])
        return f"{dir_name}_{c['title']}" if c else dir_name

    if not dir_t and len(mds) > 1:
        dir_name = _dir_name(lib, mds[0]["path"])
        names = [m["path"].rsplit("/", 1)[-1] for m in mds]
        if all(n.isdigit() for n in names):
            return (f"{dir_name}_第{min(int(n) for n in names)}"
                    f"-{max(int(n) for n in names)}章")
        return f"{dir_name}_选集"

    chains = [lib.dir_chain(m["path"]) for m in mds]
    common: list[ChainNode] = []
    for level in zip(*chains):
        keys = {(c.get("name"), c.get("title")) for c in level}
        if len(keys) == 1:
            common.append(level[0])
        else:
            break
    sub = common[1:] if len(common) > 1 else common
    if sub:
        return chain_label(sub, " ") + "_选集"
    return (chains[0][0].get("title", "") if chains and chains[0] else "") \
        + "_选集"


__all__ = [
    "DEFAULT_CONFIG", "total_items",
    "safe_name", "auto_name", "chain_label",
]