# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一 Markdown 层的**节点契约**。

解析层（``parser.py``）把 markdown 文本归一化成 ``list[Block]``；三个渲染器
（``html.py`` / ``text.py`` / ``docx.py``）只消费这份节点树 —— 谁也不再去读
原始 markdown 文本，更不做正则改写。

节点故意保持「哑数据」：

- 不含 URL / 文件路径 / 鉴权信息 —— 图片 ``src``、链接 ``href`` 都是**原文**；
  变成可用 URL 是渲染期策略回调（``policy.ImageResolver`` /
  ``policy.LinkPolicy``）的职责；
- 不含渲染知识 —— 标题用什么字号、表格怎么画，由各渲染器决定。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator

__all__ = [
    "BK", "IK", "Inline", "Block",
    "iter_blocks", "iter_inlines", "collect_images", "table_rows",
    "iter_footnote_refs", "iter_footnote_defs", "number_footnotes",
]


class BK:
    """块级节点 kind。"""

    PARAGRAPH = "paragraph"
    HEADING = "heading"
    LIST = "list"
    ITEM = "list_item"
    QUOTE = "blockquote"
    TABLE = "table"
    CODE = "code"
    HR = "hr"
    FOOTNOTE = "footnote_def"
    HTML = "html"


class IK:
    """行内节点 kind。"""

    TEXT = "text"
    STRONG = "strong"
    EM = "em"
    DEL = "del"
    CODE = "code"
    LINK = "link"
    IMAGE = "image"
    FOOTNOTE_REF = "footnote_ref"
    SOFTBREAK = "softbreak"
    HARDBREAK = "hardbreak"
    HTML = "html"


@dataclass
class Inline:
    """行内节点。

    - ``text``：展示文本；``image`` 时是 alt（无 alt 为空串）
    - ``href``：``link`` / ``image`` 的目标（原文，未改写）；``image`` 的 title
      放 ``extra["title"]``
    - ``children``：``strong`` / ``em`` / ``del`` / ``link`` 的内嵌行内
    - ``extra``：扩展位（如 ``footnote_ref`` 的 ``label`` / ``index``）
    """

    kind: str
    text: str = ""
    href: str = ""
    children: list["Inline"] = field(default_factory=list)
    # 开放形态：解析器附加字段，键由扩展插件决定
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def title(self) -> str:
        return str(self.extra.get("title") or "")


@dataclass
class Block:
    """块级节点。

    - ``level``：``heading`` 的级别（1-6）；``list`` 的嵌套深度（从 1 起）
    - ``ordered`` / ``start`` / ``marker``：列表语义
    - ``tight``：紧凑列表（渲染时列表项内的段落不额外包一层 <p>）
    - ``items``：``list`` → 列表项；``list_item`` / ``blockquote`` /
      ``footnote_def`` → 内部块
    - ``inline``：``paragraph`` / ``heading`` 的行内内容
    - ``text`` / ``info``：``code`` 的正文与语言标记；``html`` 的原文
    - ``extra``：扩展位（``table`` 的 align / head / rows；``list_item`` 的
      task / checked；``footnote_def`` 的 label / index）
    """

    kind: str
    level: int = 0
    ordered: bool = False
    start: int = 1
    tight: bool = True
    marker: str = ""
    items: list["Block"] = field(default_factory=list)
    inline: list["Inline"] = field(default_factory=list)
    text: str = ""
    info: str = ""
    # 开放形态：解析器附加字段，键由扩展插件决定
    extra: dict[str, Any] = field(default_factory=dict)


# =========================================================================== #
# 遍历工具（渲染器与测试共用）
# =========================================================================== #

def iter_blocks(blocks: list[Block]) -> Iterator[Block]:
    """深度优先遍历块级节点（不进入行内）。"""
    for b in blocks or ():
        yield b
        if b.items:
            yield from iter_blocks(b.items)


def iter_inlines(inlines: list[Inline]) -> Iterator[Inline]:
    """深度优先遍历行内节点。"""
    for i in inlines or ():
        yield i
        if i.children:
            yield from iter_inlines(i.children)


def collect_images(blocks: list[Block]) -> list[tuple[str, str, str]]:
    """收集文档里所有图片引用：``(alt, src, title)``，按出现顺序、不去重。

    供「图片预热」使用（替代行级正则扫描）：预热与渲染读同一棵树，不会
    出现「预热收集到的图与渲染出的图不一致」。
    """
    out: list[tuple[str, str, str]] = []
    for b in iter_blocks(blocks):
        for inl in _block_inlines(b):
            for node in iter_inlines([inl]):
                if node.kind == IK.IMAGE:
                    out.append((node.text, node.href, node.title))
    return out


def table_rows(b: Block) -> list[list[list[Inline]]]:
    """表格的「表头 + 数据行」：``[[[Inline…]…]…]``（行 → 单元格 → 行内）。"""
    if b.kind != BK.TABLE:
        return []
    head = [row for row in list(b.extra.get("head") or [])]
    rows = [row for row in list(b.extra.get("rows") or [])]
    return head + rows


def _block_inlines(b: Block) -> Iterator[Inline]:
    """块自身的行内内容（含表格单元格）。"""
    if b.inline:
        yield from b.inline
    for row in table_rows(b):
        for cell in row:
            yield from cell


def iter_footnote_refs(blocks: list[Block]) -> Iterator[Inline]:
    """按文档顺序产出脚注引用节点。"""
    for b in iter_blocks(blocks):
        for inl in _block_inlines(b):
            for node in iter_inlines([inl]):
                if node.kind == IK.FOOTNOTE_REF:
                    yield node


def iter_footnote_defs(blocks: list[Block]) -> Iterator[Block]:
    """按文档顺序产出脚注定义块。"""
    for b in iter_blocks(blocks):
        if b.kind == BK.FOOTNOTE:
            yield b


def number_footnotes(blocks: list[Block]) -> dict[str, int]:
    """按「首次引用顺序」给脚注编号，写回 ``extra["index"]``；返回 label → 编号。

    - 引用与定义共用同一编号；只定义未引用、或先引用后定义都能正确处理；
    - 定义块写 ``extra["index"]``（未引用 → 0，表示不编号）。
    """
    numbers: dict[str, int] = {}
    for ref in iter_footnote_refs(blocks):
        label = str(ref.extra.get("label") or "")
        if not label or label in numbers:
            continue
        numbers[label] = len(numbers) + 1
    for ref in iter_footnote_refs(blocks):
        label = str(ref.extra.get("label") or "")
        if label:
            ref.extra["index"] = numbers.get(label, 0)
    for block in iter_footnote_defs(blocks):
        label = str(block.extra.get("label") or "")
        block.extra["index"] = numbers.get(label, 0)
    return numbers
