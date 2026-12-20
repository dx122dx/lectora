# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一 md 层：DOCX 渲染器（真 Word 结构 + 既有能力不回退）。

守门点：

- 图片：``load_image`` 拿到字节 → 12cm 居中插图 + 灰色 alt 题注；缺图 → 灰色
  ``[图片：alt]``；
- 段落字体 / 字号走 Normal 样式，标题层级用 Heading 样式；
- XML 非法控制字符（``\\x02`` / ``\\x0c`` / ``\\x1f``）必须清洗掉，否则写 run 抛错；
- 章末「注：」列表（python-docx 没有脚注 API）；
- 列表 / 表格 / 引用 / 链接必须是真 Word 结构（不能是原文照抄）。
"""
from __future__ import annotations

import base64
import zipfile

from docx import Document
from docx.oxml.ns import qn

from lectora.lib.markdown import parse
from lectora.lib.markdown.docx import DocxRenderer, DocxStyle, table_factory, xml_text

#: 真实可用的 1x1 PNG（python-docx 会解析图片头，假数据会被拒）
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==")


def _adder(doc):
    def add():
        return doc.add_paragraph()
    return add


def _style(p) -> str:
    """段落样式名（``style`` 可能为 None，读属性前兜一下）。"""
    return str(p.style.name) if p.style is not None else ""


def _by_style(doc, name: str) -> list:
    return [p for p in doc.paragraphs if _style(p) == name]


def _render(md: str, *, load_image=None, style: DocxStyle | None = None,
            links=None):
    doc = Document()
    renderer = DocxRenderer(add_para=_adder(doc),
                            table_factory=table_factory(doc),
                            load_image=load_image,
                            style=style or DocxStyle())
    renderer.render(parse(md), links=links)
    return doc


def _save_tmp(doc, tmp_path, name: str = "out.docx"):
    path = tmp_path / name
    doc.save(str(path))
    return path


# --------------------------------------------------------------------------- #
# 文本与结构
# --------------------------------------------------------------------------- #

def test_paragraph_and_heading_styles():
    doc = _render("# 大标题\n\n正文一段。\n")
    heads = [p for p in doc.paragraphs if _style(p).startswith("Heading")]
    assert heads and heads[0].text == "大标题"
    assert heads[0].runs[0].bold is True
    assert any(p.text == "正文一段。" for p in doc.paragraphs)


def test_inline_marks_and_code():
    doc = _render("**粗** *斜* ~~删~~ `码`\n")
    runs = doc.paragraphs[0].runs
    by_text = {r.text: r for r in runs if r.text.strip()}
    assert by_text["粗"].bold is True
    assert by_text["斜"].italic is True
    assert by_text["删"].font.strike is True
    assert by_text["码"].font.name == "Consolas"


def test_lists_use_word_styles():
    doc = _render("- 甲\n- 乙\n\n1. 一\n")
    bullets = _by_style(doc, "List Bullet")
    numbers = _by_style(doc, "List Number")
    assert [p.text for p in bullets] == ["甲", "乙"]
    assert [p.text for p in numbers] == ["一"]


def test_task_items_prefixed():
    doc = _render("- [ ] 待办\n- [x] 完成\n")
    texts = [p.text for p in doc.paragraphs]
    assert "☐ 待办" in texts and "☑ 完成" in texts


def test_table_is_real_table():
    doc = _render("| A | B |\n| --- | :--: |\n| a1 | b1 |\n")
    assert len(doc.tables) == 1
    table = doc.tables[0]
    assert [[c.text for c in r.cells] for r in table.rows] == [["A", "B"],
                                                             ["a1", "b1"]]
    assert table.rows[0].cells[0].paragraphs[0].runs[0].bold is True


def test_blockquote_uses_quote_style():
    doc = _render("> 引用一行\n")
    quotes = _by_style(doc, "Quote")
    assert quotes and "引用一行" in quotes[0].text


def test_code_block_monospace():
    doc = _render("```py\nprint(1)\n```\n")
    code_runs = [r for p in doc.paragraphs for r in p.runs
                 if r.font.name == "Consolas"]
    assert any(r.text == "print(1)" for r in code_runs)


def test_hr_has_bottom_border():
    doc = _render("---\n")
    xml = doc.paragraphs[0]._p.xml
    assert "w:pBdr" in xml and "w:bottom" in xml


def test_external_link_is_real_hyperlink():
    doc = _render("[外链](https://example.com/a)\n")
    xml = doc.paragraphs[0]._p.xml
    assert "w:hyperlink" in xml
    assert any("example.com" in rel.target_ref
               for rel in doc.part.rels.values())


def test_internal_link_degrades_to_text():
    doc = _render("[章节](Halu/0001/0001)\n")
    para = doc.paragraphs[0]
    assert para.text == "章节"
    assert "w:hyperlink" not in para._p.xml


def test_many_hyperlinks_get_one_rel_each(tmp_path):
    """链接关系不重复也不撞号（python-docx 的 relate_to 每次线性查重 → O(n²)）。

    只断言结构不变量：N 条链接 = N 个关系、rId 唯一、重开文档后仍解析得出。
    """
    doc = _render("\n\n".join(f"[链接{i}](https://example.com/{i})"
                              for i in range(50)))
    path = _save_tmp(doc, tmp_path)
    reopened = Document(str(path))
    rels = [r for r in reopened.part.rels.values()
            if r.reltype.endswith("hyperlink")]
    assert len(rels) == 50
    assert len({r.rId for r in rels}) == 50
    assert len(reopened.paragraphs) == 50
    assert all("w:hyperlink" in p._p.xml for p in reopened.paragraphs)


def test_duplicate_hyperlink_reuses_relationship():
    doc = _render("[甲](https://example.com/a)\n\n[乙](https://example.com/a)\n")
    rels = [r for r in doc.part.rels.values()
            if r.reltype.endswith("hyperlink")]
    assert len(rels) == 1                      # 同一 URL 只建一条关系
    assert all("w:hyperlink" in p._p.xml for p in doc.paragraphs)


def test_plain_run_fast_path_keeps_whitespace_and_tabs():
    """正文 run 快路径与 python-docx 等价：空白保留、制表符仍交给它折成 w:tab。"""
    from lectora.lib.markdown.docx import _append_plain_run

    doc = Document()
    para = doc.add_paragraph()
    assert _append_plain_run(para, "  前后  ") is True
    assert 'xml:space="preserve"' in para._p.xml
    assert para.text == "  前后  "
    assert _append_plain_run(para, "带\t制表") is False    # 制表符交给 python-docx

    tabbed = _render("前\t后\n").paragraphs[0]
    assert "<w:tab/>" in tabbed._p.xml         # 没有被写成字面 \t
    assert tabbed.text == "前\t后"


def test_raw_html_whitelist_in_docx():
    doc = _render("行内 <b>粗</b> 与 <script>x</script>\n")
    text = doc.paragraphs[0].text
    assert "粗" in text and "<script>" not in text and "x" in text


# --------------------------------------------------------------------------- #
# 图片
# --------------------------------------------------------------------------- #

def test_image_embedded_and_captioned(tmp_path):
    seen: list[str] = []

    def load(src: str):
        seen.append(src)
        return _PNG

    doc = _render("![风景](get://assets/cache/x.png)\n", load_image=load)
    assert seen == ["get://assets/cache/x.png"]
    assert len(doc.inline_shapes) == 1              # 真的插了图
    captions = [p.text for p in doc.paragraphs if p.text == "风景"]
    assert captions, [p.text for p in doc.paragraphs]
    path = _save_tmp(doc, tmp_path)
    with zipfile.ZipFile(path) as zf:
        assert "word/media/" in " ".join(zf.namelist())


def test_image_missing_placeholder():
    doc = _render("![风景](get://assets/nope.png)", load_image=lambda src: None)
    texts = [p.text for p in doc.paragraphs]
    assert "[图片：风景]" in texts
    assert len(doc.inline_shapes) == 0


def test_image_loader_raises_degrades_to_placeholder():
    """单图加载抛异常不能打断整本导出。"""
    def boom(src: str):
        raise OSError("下载失败")

    doc = _render("![风景](get://assets/x.png)", load_image=boom)
    assert "[图片：风景]" in [p.text for p in doc.paragraphs]


# --------------------------------------------------------------------------- #
# 清洗与脚注
# --------------------------------------------------------------------------- #

def test_illegal_control_chars_stripped():
    assert xml_text("正\x00常\x02文\x0c本\x1f") == "正常文本"
    doc = _render("正文\x0c换页\x02坏\x1f字\n")
    text = "".join(p.text for p in doc.paragraphs)
    assert "正文" in text and "换页" in text and "坏" in text and "字" in text
    for bad in ("\x0c", "\x02", "\x1f", "\x00"):
        assert bad not in text


def test_footnotes_render_as_notes_section():
    doc = _render("正文[^1]\n\n[^1]: 注文内容\n")
    texts = [p.text for p in doc.paragraphs]
    assert texts[0] == "正文[1]"
    assert "注：" in texts
    assert any(t.startswith("[1] 注文内容") for t in texts)


def test_empty_blocks_render_nothing():
    doc = _render("")
    assert doc.paragraphs == [] or all(not p.text for p in doc.paragraphs)


def test_sect_pr_kept_last(tmp_path):
    """表格 / 段落都必须插在 sectPr 之前（否则 Word 打不开）。"""
    doc = _render("段落\n\n| A |\n| --- |\n| a |\n\n再来一段\n")
    path = _save_tmp(doc, tmp_path)
    reopened = Document(str(path))
    body = reopened.element.body
    assert body[-1].tag == qn("w:sectPr")
    assert len(reopened.tables) == 1
