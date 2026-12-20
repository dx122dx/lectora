# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一 md 层：解析与节点归一化（``lectora.lib.markdown``）。"""
from __future__ import annotations

from lectora.lib.markdown import BK, IK, iter_footnote_defs, iter_footnote_refs, parse


def _kinds(blocks, kind):
    return [b for b in blocks if b.kind == kind]


def test_front_matter_stripped():
    blocks = parse("---\ntitle: 标题\ntype: volume\n---\n正文\n")
    assert [b.kind for b in blocks] == [BK.PARAGRAPH]
    assert blocks[0].inline[0].text == "正文"


def test_heading_levels_and_paragraph():
    blocks = parse("# 一级\n\n## 二级\n\n正文\n")
    heads = _kinds(blocks, BK.HEADING)
    assert [b.level for b in heads] == [1, 2]
    assert _kinds(blocks, BK.PARAGRAPH)[0].inline[0].text == "正文"


def test_inline_marks():
    b = parse("**粗** *斜* ~~删~~ `码`\n")[0]
    marks = {i.kind: i for i in b.inline if i.kind != IK.TEXT}
    assert set(marks) == {IK.STRONG, IK.EM, IK.DEL, IK.CODE}
    assert marks[IK.STRONG].children[0].text == "粗"
    assert marks[IK.EM].children[0].text == "斜"
    assert marks[IK.CODE].text == "码"


def test_softbreak_and_hardbreak():
    b = parse("第一行\n第二行  \n第三行\n")[0]
    kinds = [i.kind for i in b.inline]
    assert IK.SOFTBREAK in kinds and IK.HARDBREAK in kinds


def test_nested_and_ordered_lists():
    blocks = parse("- 一\n  - 一之一\n\n3. 三\n4. 四\n")
    lists = _kinds(blocks, BK.LIST)
    assert len(lists) == 2
    outer, ordered = lists
    assert outer.ordered is False and outer.level == 1
    inner = [b for b in outer.items[0].items if b.kind == BK.LIST]
    assert inner and inner[0].level == 2
    assert ordered.ordered is True and ordered.start == 3
    assert len(ordered.items) == 2


def test_blockquote_and_code_and_hr():
    blocks = parse("> 引用\n\n```py\nprint(1)\n```\n\n---\n")
    assert _kinds(blocks, BK.QUOTE)[0].items[0].inline[0].text == "引用"
    code = _kinds(blocks, BK.CODE)[0]
    assert code.info == "py" and "print(1)" in code.text
    assert _kinds(blocks, BK.HR)


def test_table_alignment_and_rows():
    blocks = parse("| A | B |\n| --- | :--: |\n| a1 | b1 |\n")
    t = _kinds(blocks, BK.TABLE)[0]
    assert t.extra["align"] == ["", "center"]
    assert len(t.extra["head"]) == 1 and len(t.extra["rows"]) == 1
    assert t.extra["head"][0][0][0].text == "A"
    assert t.extra["rows"][0][0][0].text == "a1"


def test_task_list_marks_items():
    items = _kinds(parse("- [ ] 待办\n- [x] 完成\n- 普通\n")[0].items, BK.ITEM)
    assert items[0].extra["task"] is True
    assert items[0].extra["checked"] is False
    assert items[1].extra["checked"] is True
    assert items[2].extra.get("task") is None
    assert items[0].items[0].inline[0].text == "待办"


def test_footnotes_numbering_and_defs():
    blocks = parse("引用甲[^a] 与 [^b]，未定义 [^zz]。\n\n"
                   "[^b]: 乙的正文\n[^a]: 甲的正文\n")
    refs = list(iter_footnote_refs(blocks))
    assert [r.extra["index"] for r in refs] == [1, 2]        # 按首次引用顺序
    defs = {d.extra["label"]: d for d in iter_footnote_defs(blocks)}
    assert set(defs) == {"a", "b"}
    assert defs["a"].extra["index"] == 1
    assert defs["b"].extra["index"] == 2
    # 未定义的引用保持字面文本
    text = "".join(i.text for i in blocks[0].inline if i.kind == IK.TEXT)
    assert "[^zz]" in text


def test_footnote_inside_code_stays_literal():
    blocks = parse("```\n[^1] not a ref\n```\n\n[^1]: 定义\n")
    assert not list(iter_footnote_refs(blocks))
    assert list(iter_footnote_defs(blocks))[0].extra["label"] == "1"


def test_cjk_adjacent_emphasis_rescued():
    """CommonMark 的左右翼规则在 CJK 开标点前会漏解析 —— 必须补救成 strong。

    ``作品**《标题》**版权`` 这种写法很常见，不补救就会在网页 / DOCX / TXT
    里露出字面星号。
    """
    for text in ("作品**《标题》**版权", "他说**“引号”**里的", "文**。**句"):
        b = parse(text)[0]
        strong = [i for i in b.inline if i.kind == IK.STRONG]
        assert len(strong) == 1, text
        assert "*" not in "".join(
            i.text for i in b.inline if i.kind == IK.TEXT), text

    # 正常写法不受影响，且不会把非强调的星号误判
    b = parse("这是**粗体**文字，5 * 3 不是斜体\n")[0]
    kinds = [i.kind for i in b.inline]
    assert IK.STRONG in kinds and IK.EM not in kinds


def test_raw_html_kept_as_nodes():
    blocks = parse("<div>块</div>\n\n行内 <b>粗</b>\n")
    assert _kinds(blocks, BK.HTML)                      # 块级原始 HTML
    inlines = [i for b in _kinds(blocks, BK.PARAGRAPH) for i in b.inline]
    assert any(i.kind == IK.HTML for i in inlines)      # 行内原始 HTML


def test_collect_images_in_order():
    from lectora.lib.markdown import collect_images
    blocks = parse("![a](x/1.png)\n\n段落 ![b](x/2.png)\n")
    assert collect_images(blocks) == [("a", "x/1.png", ""), ("b", "x/2.png", "")]


def test_parse_safe_falls_back_on_bad_input():
    from lectora.lib.markdown import BK as _BK, IK as _IK, parse_safe
    blocks = parse_safe("正文\n")
    assert [b.kind for b in blocks] == [_BK.PARAGRAPH]
    assert blocks[0].inline[0].kind == _IK.TEXT
