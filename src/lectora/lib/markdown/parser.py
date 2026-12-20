# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""解析层：markdown 文本 → 节点树（``nodes.Block`` 列表）。

用 ``markdown-it-py``（commonmark 预设 + 表格 / 删除线）产出 token 流，
再归一化成 :mod:`lectora.lib.markdown.nodes` 的哑数据。**只做语法到结构的翻译**：
这里不认识 assets、URI、AssetStore、docx。

在标准 CommonMark 之外补齐两条本项目语料需要的语法（都在本包内实现，
不引新依赖）：

- 脚注（``[^label]`` / ``[^label]: 正文``）—— 见 :mod:`plugins`
- 任务列表（``- [ ] `` / ``- [x] ``）—— 归一化阶段剥前缀
"""
from __future__ import annotations

import re
import threading
import urllib.parse
from typing import Any, Optional

from markdown_it import MarkdownIt
from markdown_it.token import Token

from lectora.components.content.frontmatter import strip_front_matter
from lectora.utils.uri_classify import is_external
from . import plugins
from .nodes import BK, IK, Block, Inline, number_footnotes

__all__ = ["create_parser", "get_parser", "parse"]

# 原始 HTML 的**无害标签白名单**（渲染期使用；语料实测只出现 b / img）：
# 白名单内保留标签（属性只留 class），白名单外整体转义成可见文本。
HTML_WHITELIST = frozenset({
    "b", "i", "u", "s", "br", "sub", "sup", "span", "code", "em", "strong",
})

_parser: Optional[MarkdownIt] = None
_lock = threading.Lock()


def create_parser() -> MarkdownIt:
    """构造解析器（无状态，可复用）。"""
    md = MarkdownIt("commonmark", {
        "html": True,          # 识别原始 HTML（渲染期过白名单，不直通）
        "breaks": False,       # 软换行 = 空格（与现状一致）
        "linkify": False,      # 不自动链接裸 URL（避免与现状漂移）
        "typographer": False,  # 不做弯引号等替换（保持原文）
    })
    md.enable(["table", "strikethrough"])
    return md


def get_parser() -> MarkdownIt:
    """进程内单例解析器（MarkdownIt 解析无共享可变状态）。"""
    global _parser
    if _parser is None:
        with _lock:
            if _parser is None:
                _parser = create_parser()
    return _parser


def parse(md_text: str, *, footnotes: bool = True) -> list[Block]:
    """markdown → 块级节点列表（已剥 front matter、已编号脚注）。"""
    body = strip_front_matter(md_text or "")
    defs: list[tuple[str, str]] = []
    if footnotes:
        body, defs = plugins.extract_footnotes(body)
    blocks = _Builder().build(get_parser().parse(body))
    for label, text in defs:
        sub = parse(text, footnotes=False)
        blocks.append(Block(kind=BK.FOOTNOTE, items=sub,
                            extra={"label": label}))
    number_footnotes(blocks)
    return blocks


# =========================================================================== #
# token → 节点
# =========================================================================== #

_INLINE_CATS = {
    "strong_open": IK.STRONG, "strong_close": IK.STRONG,
    "em_open": IK.EM, "em_close": IK.EM,
    "s_open": IK.DEL, "s_close": IK.DEL,
    "del_open": IK.DEL, "del_close": IK.DEL,
}
_INLINE_CLOSE = frozenset({
    "strong_close", "em_close", "s_close", "del_close", "link_close",
})

# 需要「容器块」承载子块的 token → 块 kind
_CONTAINER = {
    "paragraph_open": BK.PARAGRAPH,
    "heading_open": BK.HEADING,
    "list_item_open": BK.ITEM,
    "blockquote_open": BK.QUOTE,
}


class _Builder:
    """token 流 → 节点树（一次线性扫描，容器用栈维护）。"""

    def __init__(self) -> None:
        self.blocks: list[Block] = []
        self._stack: list[Block] = []

    # ---- 工具 ---- #
    def _target(self) -> list[Block]:
        return self._stack[-1].items if self._stack else self.blocks

    def _open(self, block: Block) -> Block:
        self._target().append(block)
        self._stack.append(block)
        return block

    def _close(self) -> None:
        if not self._stack:
            return
        block = self._stack.pop()
        if block.kind == BK.ITEM:
            _mark_task_item(block)

    def _list_depth(self) -> int:
        return sum(1 for b in self._stack if b.kind == BK.LIST) + 1

    # ---- 主循环 ---- #
    def build(self, tokens: list[Token]) -> list[Block]:
        cur_cell: Optional[list[Inline]] = None
        cur_row: Optional[list[list[Inline]]] = None
        in_head = False
        table: Optional[Block] = None

        for tok in tokens:
            t = tok.type

            # -------- 行内 -------- #
            if t == "inline":
                nodes = _inline_nodes(tok.children)
                if cur_cell is not None:
                    cur_cell.extend(nodes)
                    continue
                top = self._stack[-1] if self._stack else None
                if top is not None and top.kind in (BK.PARAGRAPH, BK.HEADING):
                    top.inline = nodes
                elif nodes:
                    self._target().append(Block(kind=BK.PARAGRAPH,
                                                inline=nodes))
                continue

            # -------- 表格 -------- #
            if t == "table_open":
                table = Block(kind=BK.TABLE,
                              extra={"align": [], "head": [], "rows": []})
                self._open(table)
                continue
            if t == "table_close":
                self._close()
                table = None
                continue
            if t == "thead_open":
                in_head = True
                continue
            if t == "thead_close":
                in_head = False
                continue
            if t == "tr_open":
                cur_row = []
                continue
            if t == "tr_close":
                if cur_row is not None and table is not None:
                    key = "head" if in_head else "rows"
                    table.extra[key].append(cur_row)
                cur_row = None
                continue
            if t in ("th_open", "td_open"):
                cur_cell = []
                # 对齐信息每列一份：只从表头（thead）收集，避免每行重复追加
                if table is not None and in_head:
                    table.extra["align"].append(_align_of(tok.attrs))
                continue
            if t in ("th_close", "td_close"):
                if cur_row is not None and cur_cell is not None:
                    cur_row.append(cur_cell)
                cur_cell = None
                continue
            if t in ("tbody_open", "tbody_close"):
                continue

            # -------- 容器块 -------- #
            if t == "bullet_list_open" or t == "ordered_list_open":
                block = Block(
                    kind=BK.LIST,
                    ordered=(t == "ordered_list_open"),
                    start=_start_of(tok.attrs),
                    level=self._list_depth(),
                )
                self._open(block)
                continue
            if t in ("bullet_list_close", "ordered_list_close"):
                self._close()
                continue
            if t in _CONTAINER:
                block = Block(kind=_CONTAINER[t],
                              level=int(tok.tag[1]) if t == "heading_open" else 0,
                              extra={"hidden": bool(tok.hidden)}
                              if t == "paragraph_open" else {})
                self._open(block)
                continue
            if t in ("paragraph_close", "heading_close",
                     "list_item_close", "blockquote_close"):
                self._close()
                continue

            # -------- 叶子块 -------- #
            if t in ("fence", "code_block"):
                self._target().append(Block(
                    kind=BK.CODE, text=str(tok.content or ""),
                    info=str(tok.info or "").strip()))
                continue
            if t == "hr":
                self._target().append(Block(kind=BK.HR))
                continue
            if t == "html_block":
                self._target().append(Block(kind=BK.HTML,
                                            text=str(tok.content or "")))
                continue
            # 其余 token 忽略，保持健壮

        while self._stack:
            self._close()
        return self.blocks


# --------------------------------------------------------------------------- #
# attrs 小工具
# --------------------------------------------------------------------------- #

def _align_of(attrs: Any) -> str:
    style = ""
    try:
        style = str(dict(attrs or {}).get("style") or "")
    except Exception:  # noqa: BLE001 —— attrs 形态异常不该打断解析
        return ""
    for name in ("left", "center", "right"):
        if name in style:
            return name
    return ""


def _start_of(attrs: Any) -> int:
    try:
        raw = dict(attrs or {}).get("start")
    except Exception:  # noqa: BLE001
        return 1
    try:
        return max(1, int(str(raw)))
    except (TypeError, ValueError):
        return 1


# --------------------------------------------------------------------------- #
# 行内 token → 行内节点
# --------------------------------------------------------------------------- #

def _inline_nodes(children: Optional[list[Token]]) -> list[Inline]:
    root: list[Inline] = []
    stack: list[list[Inline]] = [root]

    def push(node: Inline) -> None:
        stack[-1].append(node)

    for c in children or ():
        ct = c.type
        if ct == "text":
            for kind, payload in plugins.split_footnote_placeholders(
                    str(c.content or "")):
                if kind == "ref":
                    push(Inline(IK.FOOTNOTE_REF, text=payload,
                                extra={"label": payload}))
                    continue
                for node in _rescue_emphasis(payload):
                    push(node)
            continue
        if ct == "code_inline":
            push(Inline(IK.CODE, text=str(c.content or "")))
            continue
        if ct == "softbreak":
            push(Inline(IK.SOFTBREAK))
            continue
        if ct == "hardbreak":
            push(Inline(IK.HARDBREAK))
            continue
        if ct == "html_inline":
            push(Inline(IK.HTML, text=str(c.content or "")))
            continue
        if ct in _INLINE_CATS and ct.endswith("_open"):
            node = Inline(_INLINE_CATS[ct])
            push(node)
            stack.append(node.children)
            continue
        if ct in _INLINE_CLOSE:
            if len(stack) > 1:
                stack.pop()
            continue
        if ct == "link_open":
            attrs = dict(c.attrs or {})
            node = Inline(IK.LINK, href=_href(attrs.get("href")),
                          extra={"title": str(attrs.get("title") or "")})
            push(node)
            stack.append(node.children)
            continue
        if ct == "image":
            attrs = dict(c.attrs or {})
            # alt 在 markdown-it 里既是 attrs["alt"] 也可能是子节点文本，
            # 取到哪个算哪个（渲染器只需要纯文本 alt）
            alt = str(attrs.get("alt") or "") or _alt_text(c.children)
            push(Inline(
                IK.IMAGE,
                text=alt,
                href=_href(attrs.get("src")),
                extra={"title": str(attrs.get("title") or "")},
            ))
            continue
        # 未知行内 token 忽略（健壮性优先）
    return root


# CommonMark 的强调「左右翼」规则在 CJK 语境下会漏掉一批写法：`**` 紧跟在汉字后、
# 又紧跟 CJK 开标点时（如 ``作品**《标题》**版权``）**不能**开强调，而中文语料里
# 这种写法很常见，不补救就会在网页 / DOCX / TXT 里露出字面星号。
#
# 补救只作用在 **text token** 上：按定义它已经在代码块 / 行内代码之外，且标准规则
# 认过的部分不会以 `**…**` 形态留在 text 里，所以正则在这里是安全的。
_EMPH_RESCUE = re.compile(
    r"\*\*(?=\S)([^*]+?)(?<=\S)\*\*"
    r"|(?<!\*)\*(?=\S)([^*\n]+?)(?<=\S)\*(?!\*)"
)


def _rescue_emphasis(text: str) -> list[Inline]:
    """把标准规则漏掉的 ``**粗体**`` / ``*斜体*`` 补成 strong / em 节点。"""
    if not text or "*" not in text:
        return [Inline(IK.TEXT, text=text)] if text else []
    out: list[Inline] = []
    pos = 0
    for m in _EMPH_RESCUE.finditer(text):
        bold, em = m.group(1), m.group(2)
        content = bold if bold is not None else em
        if not content or content.strip() != content:
            continue
        if m.start() > pos:
            out.append(Inline(IK.TEXT, text=text[pos:m.start()]))
        out.append(Inline(
            IK.STRONG if bold is not None else IK.EM,
            children=[Inline(IK.TEXT, text=content)],
        ))
        pos = m.end()
    if pos < len(text):
        out.append(Inline(IK.TEXT, text=text[pos:]))
    return out


def _href(raw: Any) -> str:
    """把 markdown-it 归一化过的 href / src 还原成**可读原文**。

    markdown-it 会做 ``normalizeLink``（CJK 等非 ASCII 一律百分号编码）；而
    站内链接、内部 URI、本地图片路径接下来都要拿它去 VFS / AssetStore 里找，
    编码形态必然对不上，因此这里解码回原文。

    **外链（http/https、``data:`` 等）保持归一化后的编码形态** —— 那是 URL
    规范要求的正确形态（``%26`` 与 ``&`` 语义不同，不能乱解）。
    """
    s = str(raw or "")
    if not s or is_external(s) or s.startswith(("data:", "mailto:", "tel:",
                                                "javascript:")):
        return s
    try:
        return urllib.parse.unquote(s)
    except Exception:  # noqa: BLE001 —— 非法 % 转义按原样
        return s


def _alt_text(children: Optional[list[Token]]) -> str:
    """图片 alt 的纯文本（markdown-it 把 alt 放在 image 的子节点里）。"""
    out: list[str] = []
    for c in children or ():
        ct = c.type
        if ct in ("text", "code_inline"):
            out.append(str(c.content or ""))
        elif ct in ("softbreak", "hardbreak"):
            out.append(" ")
        elif getattr(c, "children", None):
            out.append(_alt_text(c.children))
    return "".join(out)


def _mark_task_item(item: Block) -> None:
    """``- [x] 文本`` → 列表项打上 task/checked，并剥掉前缀。"""
    first = item.items[0] if item.items else None
    if first is None or first.kind != BK.PARAGRAPH or not first.inline:
        return
    head = first.inline[0]
    if head.kind != IK.TEXT:
        return
    text = head.text
    if len(text) < 3 or not text.startswith("[") or text[2] != "]":
        return
    mark = text[1]
    if mark not in (" ", "x", "X"):
        return
    rest = text[3:]
    if rest.startswith(" "):
        rest = rest[1:]
    if not rest and len(first.inline) == 1:
        return
    head.text = rest
    if not rest:
        first.inline.pop(0)
    item.extra["task"] = True
    item.extra["checked"] = mark.lower() == "x"
