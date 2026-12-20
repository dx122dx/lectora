# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""DOCX 渲染器：节点树 → python-docx 文档（真正的 Word 结构）。

职责边界（与统一 md 层一致）：

- **只做「块 → 写入器」的映射**：分节（每卷一节）、页眉、页面尺寸 / 页边距 /
  分栏、页码域、每章进度上报由 ``builtins/export.py`` 编排；
- 段落一律走调用方给的 **O(1) 段落工厂**（``add_para``）—— python-docx 的
  ``add_paragraph`` 每段都要扫 body 找末尾 sectPr（O(n)，大文档 O(n²)）；
- 表格同理：调用方用 :func:`table_factory` 在「临时摘掉 sectPr」的窗口内调用
  ``_body.add_table``（否则插入同样随文档增长）；
- 图片由调用方给的 ``load_image(src) -> bytes | None`` 提供（走 ``AssetStore`` +
  调用者 token，鉴权仍在 ``SecurityManager``）；缺图 → 灰色 ``[图片：alt]``；
- 脚注：python-docx 没有脚注 API → 章末「注：」列表（与 HTML / 文本渲染器同一
  语义：正文上标 ``[n]``，末尾列注）。

渲染映射：

    标题      → Heading 1-6 样式（Word 导航窗格可用）+ 显式字体字号
    段落      → 普通段落（Normal 样式承载字体 / 字号 / 行距）
    列表      → List Bullet / List Number 样式（模板自带 numPr，Word 真编号）
    引用      → Quote 样式
    表格      → Table Grid 真表格（表头加粗）
    代码块    → 等宽字体 + 缩进（模板里没有 Source Code 样式）
    链接      → 真超链接（w:hyperlink + 关系项）；站内 ``#`` 链接退化为纯文本
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterator, Optional

from lectora.utils.text import xml_safe
from .nodes import BK, IK, Block, Inline

if TYPE_CHECKING:  # 仅类型：python-docx 在各渲染函数内惰性 import
    from docx.table import Table
    from docx.text.paragraph import Paragraph

__all__ = ["DocxStyle", "DocxRenderer", "xml_text", "table_factory"]

_TAG_RE = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]*)[^>]*>")


def xml_text(value: Any) -> str:
    """转成可写进 docx 的文本（剔除 XML 非法控制字符）。

    实现统一在 ``utils.text.xml_safe``（HTML / EPUB 走同一条规则）。
    """
    return xml_safe(value)


class _HyperlinkRels:
    """文档级 ``URL → rId`` 缓存（每个 part 一份）。

    python-docx 的 ``Part.relate_to`` 每次都要**线性扫全部关系**做查重：链接
    数以千计时整本导出会退化成 O(n²)（实测 1500 条链接占掉 3/4 渲染时间）。
    ``Relationships`` 本身就是 ``rId → rel`` 的字典，这里自己算下一个 rId
    直接写入，查重交给缓存（同一 URL 只建一次关系）。
    """

    def __init__(self) -> None:
        self._by_url: dict[tuple[str, str], str] = {}
        self._next: dict[str, int] = {}

    def rid(self, part: Any, url: str) -> str:
        from docx.opc.constants import RELATIONSHIP_TYPE as RT

        pname = str(getattr(part, "partname", ""))
        key = (pname, url)
        hit = self._by_url.get(key)
        if hit is not None:
            return hit
        rels = part.rels
        n = self._next.get(pname)
        if n is None:
            n = _max_rid(rels) + 1
        self._next[pname] = n + 1
        r_id = f"rId{n}"
        rels.add_relationship(RT.HYPERLINK, url, r_id, is_external=True)
        self._by_url[key] = r_id
        return r_id


def _max_rid(rels: Any) -> int:
    """现有 ``rId<N>`` 的最大 N（自建 rId 从这里往上发，避免撞号）。"""
    top = 0
    for r_id in rels:
        s = str(r_id)
        if s.startswith("rId") and s[3:].isdigit():
            top = max(top, int(s[3:]))
    return top


@dataclass
class DocxStyle:
    """输出样式（导出参数）：字体 / 字号 / 行距 / 图片宽度。

    ``font`` 为空串 = 不指定字体（交给 Word 默认），与导出的 ``font`` 档位
    「留空即不改样式字体」保持一致。
    """

    font: str = ""
    size: float = 12.0
    line_height: float = 1.5
    image_width_cm: float = 12.0
    caption_ratio: float = 0.75
    mono_font: str = "Consolas"


# =========================================================================== #
# 表格工厂（O(1) 插入）
# =========================================================================== #

def table_factory(doc: Any) -> Callable[[int, int], Table]:
    """返回 ``add_table(rows, cols) -> Table``：插到 sectPr 之前且 **O(1)**。

    python-docx 的 ``Document.add_table`` 同样走 ``insert_element_before
    ('w:sectPr')``（每行 O(n)）；把末尾 sectPr 临时摘下再调 ``_body.add_table``，
    插入退化为 append（顺序仍正确），完成后立刻挂回。
    """
    from docx.oxml.ns import qn

    body = doc.element.body

    def add_table(rows: int, cols: int) -> Table:
        sect = body.find(qn("w:sectPr"))
        width = None
        if sect is not None:
            try:
                width = doc._block_width        # 必须在摘下 sectPr 之前取
            except Exception:                   # noqa: BLE001 —— 异常就用默认宽度
                width = None
            body.remove(sect)
        try:
            table = doc._body.add_table(rows, cols, width)
        finally:
            if sect is not None:
                body.append(sect)
        table.style = "Table Grid"
        return table

    return add_table


# =========================================================================== #
# 渲染器
# =========================================================================== #

class DocxRenderer:
    """节点树 → docx。调用方提供段落工厂 / 表格工厂 / 图片加载器。"""

    def __init__(self, *, add_para: Callable[[], Paragraph],
                 table_factory: Callable[[int, int], Table],
                 load_image: Optional[Callable[[str], Optional[bytes]]] = None,
                 style: Optional[DocxStyle] = None) -> None:
        self.add_para: Callable[[], Paragraph] = add_para
        self.add_table: Callable[[int, int], Table] = table_factory
        self.load_image: Optional[Callable[[str], Optional[bytes]]] = load_image
        self.style: DocxStyle = style or DocxStyle()
        self._links: Any = None
        # 一个渲染器 = 一份文档：链接关系的 rId 缓存跟着它的生命周期
        self._rels: _HyperlinkRels = _HyperlinkRels()

    # ---- 对外 ---- #
    def render(self, blocks: list[Block], *, links: Any = None) -> None:
        """渲染一串块（含章末「注：」列表）。

        ``links``：可选的链接策略（``markdown.policy``）—— 章节之间 md_path /
        wiki 配置不同，因此按章传入；不传则 href 原样。
        """
        prev, self._links = self._links, links
        try:
            for b in (blocks or []):
                self.block(b)
            self._render_notes(list(blocks or []))
        finally:
            self._links = prev

    # ---- 块 ---- #
    def block(self, b: Block, *, level: int = 0) -> None:
        kind = b.kind
        if kind == BK.PARAGRAPH:
            self._paragraph(b, level=level)
        elif kind == BK.HEADING:
            self._heading(b)
        elif kind == BK.LIST:
            self._list(b, level=level)
        elif kind == BK.ITEM:
            self._blocks_flat(b.items, level=level)
        elif kind == BK.QUOTE:
            for inner in b.items:
                self._quote_block(inner, level=level)
        elif kind == BK.TABLE:
            self._table(b)
        elif kind == BK.CODE:
            self._code(b)
        elif kind == BK.HR:
            self._hr()
        elif kind == BK.HTML:
            self._html_block(b.text)
        # footnote_def：统一在 _render_notes 里输出

    def _blocks_flat(self, blocks: list[Block], *, level: int = 0) -> None:
        for b in blocks or ():
            self.block(b, level=level)

    def _paragraph(self, b: Block, *, level: int = 0) -> None:
        nodes = b.inline or []
        if not nodes:
            return
        para: Any = None
        for node in nodes:
            if node.kind == IK.IMAGE:
                para = None                       # 图片另起居中段落
                self._image(node)
                continue
            if para is None:
                para = self.add_para()
                if b.extra.get("hidden") or level:
                    para.paragraph_format.space_after = self._pt(0)
            self._run_nodes(para, node)

    def _heading(self, b: Block) -> None:
        level = min(max(int(b.level or 1), 1), 6)
        para = self.add_para()
        try:
            para.style = f"Heading {level}"
        except KeyError:
            pass
        bump = max(0, 5 - level)
        self._run_nodes(para, Inline(IK.TEXT, text=self._plain(b.inline)),
                        size=self.style.size + bump, bold=True)

    def _list(self, b: Block, *, level: int = 0) -> None:
        style_name = "List Number" if b.ordered else "List Bullet"
        indent_level = min(level + (b.level - 1 if b.level else 0), 8)
        for item in b.items:
            prefix = ""
            if item.extra.get("task"):
                prefix = "☑ " if item.extra.get("checked") else "☐ "
            first = True
            for inner in item.items:
                if inner.kind == BK.LIST:
                    self._list(inner, level=level + 1)
                    continue
                if inner.kind == BK.PARAGRAPH and first:
                    para = self.add_para()
                    self._apply_list_style(para, style_name, indent_level)
                    para.paragraph_format.space_after = self._pt(0)
                    if prefix:
                        self._run_nodes(para, Inline(IK.TEXT, text=prefix))
                    for node in inner.inline:
                        if node.kind == IK.IMAGE:
                            self._image(node)
                            continue
                        self._run_nodes(para, node)
                    first = False
                    continue
                self.block(inner, level=level + 1)

    def _apply_list_style(self, para: Any, style_name: str,
                          level: int) -> None:
        try:
            para.style = style_name
        except KeyError:                          # 模板缺样式 → 手写缩进
            para.paragraph_format.left_indent = self._cm(0.6 * (level + 1))
        else:
            if level:
                para.paragraph_format.left_indent = self._cm(0.6 * level)

    def _quote_block(self, b: Block, *, level: int) -> None:
        if b.kind == BK.PARAGRAPH:
            para = self.add_para()
            try:
                para.style = "Quote"
            except KeyError:
                para.paragraph_format.left_indent = self._cm(0.6)
            for node in b.inline:
                if node.kind == IK.IMAGE:
                    self._image(node)
                    continue
                self._run_nodes(para, node)
            return
        if b.kind == BK.TABLE:
            self._table(b)
            return
        self.block(b, level=level + 1)

    def _table(self, b: Block) -> None:
        head = list(b.extra.get("head") or [])
        rows = list(b.extra.get("rows") or [])
        n_rows = len(head) + len(rows)
        n_cols = max([len(r) for r in head + rows] or [0])
        if not n_rows or not n_cols:
            return
        table = self.add_table(n_rows, n_cols)
        idx = 0
        for row in head + rows:
            is_head = idx < len(head)
            for col, cell_nodes in enumerate(row[:n_cols]):
                cell = table.rows[idx].cells[col]
                para = cell.paragraphs[0]
                if is_head:
                    para.paragraph_format.space_after = self._pt(0)
                for node in cell_nodes:
                    if node.kind == IK.IMAGE:
                        self._image(node)
                        continue
                    self._run_nodes(para, node, bold=is_head,
                                    size=self.style.size - 1)
            idx += 1

    def _code(self, b: Block) -> None:
        from docx.shared import Pt
        for line in (b.text or "").rstrip("\n").splitlines() or [""]:
            para = self.add_para()
            para.paragraph_format.left_indent = self._cm(0.6)
            para.paragraph_format.space_after = self._pt(0)
            para.paragraph_format.line_spacing = 1.0
            run = para.add_run(xml_text(line) or "\u00a0")
            run.font.name = self.style.mono_font
            run.font.size = Pt(max(self.style.size - 1, 6))

    def _hr(self) -> None:
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        para = self.add_para()
        pPr = para._p.get_or_add_pPr()
        borders = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), "6")
        bottom.set(qn("w:space"), "1")
        bottom.set(qn("w:color"), "999999")
        borders.append(bottom)
        pPr.append(borders)

    def _html_block(self, raw: str) -> None:
        text = _TAG_RE.sub("", xml_text(raw)).strip()
        if not text:
            return
        para = self.add_para()
        for i, line in enumerate(text.splitlines()):
            if i:
                para.add_run().add_break()
            self._run_nodes(para, Inline(IK.TEXT, text=line))

    # ---- 图片 ---- #
    def _image(self, node: Inline) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Cm, Pt, RGBColor

        alt = xml_text(node.text)
        data = None
        if node.href and self.load_image is not None:
            try:
                data = self.load_image(node.href)
            except Exception:                     # noqa: BLE001 —— 单图失败不打断导出
                data = None
        para = self.add_para()
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if data:
            import io
            try:
                para.add_run().add_picture(io.BytesIO(data),
                                           width=Cm(self.style.image_width_cm))
            except Exception:                     # noqa: BLE001 —— 坏图退化为占位
                data = None
        if not data:
            run = para.add_run(xml_text(f"[图片：{alt}]" if alt else "[图片]"))
            run.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
            return
        caption = (alt or node.title).strip()
        if caption:
            cap = self.add_para()
            cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = cap.add_run(xml_text(caption))
            run.font.size = Pt(max(self.style.size * self.style.caption_ratio,
                                   1.0))
            run.font.color.rgb = RGBColor(0x88, 0x88, 0x88)

    # ---- 章末注 ---- #
    def _render_notes(self, blocks: list[Block]) -> None:
        notes = [(int(b.extra.get("index") or 0), b) for b in _iter(blocks)
                 if b.kind == BK.FOOTNOTE and int(b.extra.get("index") or 0) > 0]
        if not notes:
            return
        from docx.shared import Pt, RGBColor

        title = self.add_para()
        run = title.add_run("注：")
        run.bold = True
        run.font.size = Pt(max(self.style.size - 1, 6))
        run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
        for idx, block in sorted(notes):
            inner: list[Any] = []
            self._collect_text(block.items, inner)
            body = xml_text(" ".join(x for x in inner if x))
            para = self.add_para()
            para.paragraph_format.left_indent = self._cm(0.6)
            para.paragraph_format.space_after = self._pt(0)
            run = para.add_run(xml_text(f"[{idx}] {body}"))
            run.font.size = Pt(max(self.style.size - 1, 6))
            run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    def _collect_text(self, blocks: list[Block], out: list[str]) -> None:
        for b in blocks:
            if b.inline:
                out.append(self._plain(b.inline))
            if b.items:
                self._collect_text(b.items, out)

    # ---- 行内 ---- #
    def _run_nodes(self, para: Paragraph, node: Inline, *, bold: bool = False,
                   italic: bool = False, size: Optional[float] = None,
                   mono: bool = False, strike: bool = False) -> None:
        kind = node.kind
        if kind == IK.TEXT:
            self._run(para, node.text, bold=bold, italic=italic, size=size,
                      mono=mono, strike=strike)
            return
        if kind == IK.CODE:
            self._run(para, node.text, bold=bold, italic=italic, size=size,
                      mono=True, strike=strike)
            return
        if kind in (IK.STRONG, IK.EM, IK.DEL):
            for child in node.children:
                self._run_nodes(para, child, bold=bold or kind == IK.STRONG,
                                italic=italic or kind == IK.EM,
                                size=size, mono=mono,
                                strike=strike or kind == IK.DEL)
            return
        if kind == IK.LINK:
            self._link(para, node, bold=bold, size=size)
            return
        if kind == IK.FOOTNOTE_REF:
            idx = int(node.extra.get("index") or 0)
            label = str(node.extra.get("label") or node.text or "")
            self._run(para, f"[{idx}]" if idx > 0 else f"[^{label}]",
                      size=size, superscript=idx > 0)
            return
        if kind in (IK.SOFTBREAK, IK.HARDBREAK):
            para.add_run().add_break()
            return
        if kind == IK.HTML:
            self._html_inline(para, node.text, bold=bold, size=size)
            return

    def _link(self, para: Any, node: Inline, *, bold: bool = False,
              size: Optional[float] = None) -> None:
        text = self._plain(node.children) or node.href
        href = node.href or ""
        if self._links is not None:
            try:
                href = self._links.rewrite(href, text)[0] or href
            except Exception:                       # noqa: BLE001 —— 策略异常不打断导出
                href = node.href or ""
        # 站内链接（``#`` + data-vfs-*）在 docx 里没有跳转目标 → 退化为纯文本
        target = (href if href.startswith(("http://", "https://", "mailto:"))
                  else "")
        if not target:
            self._run(para, text, bold=bold, size=size, color="3B6EA5")
            return
        _add_hyperlink(para, target, xml_text(text), font=self.style.font,
                       size=size or self.style.size, bold=bold,
                       rels=self._rels)

    def _html_inline(self, para: Any, raw: str, *, bold: bool = False,
                     size: Optional[float] = None) -> None:
        """白名单标签映射成 run 属性；白名单外只保留文字（标签丢弃）。"""
        text = str(raw or "")
        pos = 0
        italic = False
        for m in _TAG_RE.finditer(text):
            if m.start() > pos:
                self._run(para, text[pos:m.start()], bold=bold, italic=italic,
                          size=size)
            name = m.group(1).lower()
            closing = m.group(0).startswith("</")
            if name == "br":
                para.add_run().add_break()
            elif name in ("b", "strong"):
                bold = not closing
            elif name in ("i", "em"):
                italic = not closing
            pos = m.end()
        if pos < len(text):
            self._run(para, text[pos:], bold=bold, italic=italic, size=size)

    def _run(self, para: Any, text: str, *, bold: bool = False,
             italic: bool = False, size: Optional[float] = None,
             mono: bool = False, strike: bool = False,
             color: str = "", superscript: bool = False) -> None:
        from docx.shared import Pt, RGBColor

        value = xml_text(text)
        if not value:
            return
        plain = not (bold or italic or strike or superscript or mono or color
                     or size is not None)
        if plain and _append_plain_run(para, value):
            return
        run = para.add_run(value)
        # 只在真的要加粗 / 斜体时才写 rPr：``run.bold = False`` 同样会建一遍
        # rPr 元素，正文（占绝大多数 run）白付这份开销。
        if bold:
            run.bold = True
        if italic:
            run.italic = True
        if strike:
            run.font.strike = True
        if superscript:
            run.font.superscript = True
        if size is not None:
            run.font.size = Pt(size)
        if mono:
            run.font.name = self.style.mono_font
        if color:
            run.font.color.rgb = RGBColor.from_string(color)

    # ---- 小工具 ---- #
    @staticmethod
    def _plain(nodes: list[Inline]) -> str:
        out: list[str] = []
        for n in nodes or ():
            if n.kind in (IK.TEXT, IK.CODE):
                out.append(n.text)
            elif n.children:
                out.append(DocxRenderer._plain(n.children))
            elif n.kind == IK.IMAGE:
                out.append(f"[图片：{n.text}]" if n.text else "[图片]")
            elif n.kind == IK.FOOTNOTE_REF:
                idx = int(n.extra.get("index") or 0)
                out.append(f"[{idx}]" if idx > 0 else "")
        return "".join(out)

    def _pt(self, value: float) -> Any:
        from docx.shared import Pt
        return Pt(value)

    def _cm(self, value: float) -> Any:
        from docx.shared import Cm
        return Cm(value)


# =========================================================================== #
# 超链接 / 辅助
# =========================================================================== #

def _append_plain_run(para: Any, text: str) -> bool:
    """正文 run 的快路径：直接造 ``w:r/w:t``；含制表符 / 换行时返回 ``False``。

    python-docx 的 ``run.text = …`` 会对每个字符跑一遍状态机（好把 ``\\t`` /
    换行折成 ``w:tab`` / ``w:br``），对**新建的纯文本 run** 是纯开销 —— 而正文
    段落里绝大多数 run 正是这种。这里按同样规则写出等价 XML（``xml:space``
    的判定也与 python-docx 一致）。
    """
    if "\t" in text or "\n" in text or "\r" in text:
        return False
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = text
    if len(text.strip()) < len(text):
        t.set(qn("xml:space"), "preserve")
    r.append(t)
    para._p.append(r)
    return True


def _add_hyperlink(para: Any, url: str, text: str, *, font: str,
                   size: float, bold: bool = False,
                   rels: Optional["_HyperlinkRels"] = None) -> None:
    """把 ``w:hyperlink``（外部关系）追加到段落末尾。

    ``rels`` 给 rId 缓存（见 :class:`_HyperlinkRels`）；不传则退回 python-docx
    的 ``relate_to``（线性查重，只适合小文档 / 单测）。
    """
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    try:
        r_id = (rels.rid(para.part, url) if rels is not None
                else para.part.relate_to(url, RT.HYPERLINK, is_external=True))
    except Exception:                              # noqa: BLE001 —— 关系建立失败退化为文本
        para.add_run(text)
        return
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    if font:                       # 空 = 不指定（跟随 Normal 样式的字体）
        fonts = OxmlElement("w:rFonts")
        fonts.set(qn("w:ascii"), font)
        fonts.set(qn("w:hAnsi"), font)
        fonts.set(qn("w:eastAsia"), font)
        rPr.append(fonts)
    if bold:
        rPr.append(OxmlElement("w:b"))
    size_el = OxmlElement("w:sz")
    size_el.set(qn("w:val"), str(int(max(size, 1) * 2)))     # 半磅
    rPr.append(size_el)
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "3B6EA5")
    rPr.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    rPr.append(underline)
    run.append(rPr)
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    run.append(t)
    link.append(run)
    para._p.append(link)


def _iter(blocks: Optional[list[Block]]) -> Iterator[Block]:
    for b in blocks or ():
        yield b
        if b.items:
            yield from _iter(b.items)


def render_docx(blocks: list[Block], *,                         # noqa: A002
                add_para: Callable[[], Paragraph],
                table_factory: Callable[[int, int], Table],
                load_image: Optional[Callable[[str], Optional[bytes]]] = None,
                style: Optional[DocxStyle] = None,
                links: Any = None) -> None:
    """门面：渲染一串块到已就绪的 docx 文档（见 :class:`DocxRenderer`）。"""
    DocxRenderer(add_para=add_para, table_factory=table_factory,
                 load_image=load_image, style=style).render(blocks, links=links)
