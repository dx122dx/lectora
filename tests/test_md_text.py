# -*- coding: utf-8 -*-
"""统一 md 层：纯文本渲染器（TXT 导出与 ``Library.get_md()["text"]`` 共用）。"""
from __future__ import annotations

from src.markdown import parse, render_text, render_with_notes


def _text(md: str) -> str:
    return render_text(parse(md))


def test_paragraphs_and_headings():
    out = _text("# 标题\n\n第一段。\n\n第二段。\n")
    assert out == "标题\n\n第一段。\n\n第二段。\n"


def test_inline_marks_flattened():
    assert _text("**粗** *斜* ~~删~~ `码`\n").strip() == "粗 斜 删 码"


def test_lists_keep_markers():
    out = _text("- 一\n- 二\n\n3. 三\n")
    assert "- 一" in out and "- 二" in out
    assert "3. 三" in out          # 有序列表保留起始编号


def test_task_list_markers():
    out = _text("- [ ] 待办\n- [x] 完成\n")
    assert "- [ ] 待办" in out and "- [x] 完成" in out


def test_blockquote_prefixed():
    out = _text("> 第一行\n> 第二行\n")
    assert "> 第一行" in out and "> 第二行" in out


def test_table_is_tab_separated():
    out = _text("| A | B |\n| --- | --- |\n| a1 | b1 |\n")
    assert "A\tB" in out and "a1\tb1" in out
    assert "|" not in out


def test_code_block_indented():
    out = _text("```py\nprint(1)\n```\n")
    assert "    print(1)" in out


def test_image_placeholder():
    assert "[图片：风景]" in _text("![风景](x/y.png)\n")
    assert "[图片]" in _text("![](x/y.png)\n")


def test_link_keeps_text_only():
    out = _text("[临高启明](https://example.com/a)\n")
    assert "临高启明" in out and "https://example.com/a" not in out


def test_raw_html_dropped():
    out = _text("行内 <b>粗</b>\n\n<div>块</div>\n")
    assert "粗" in out
    assert "<b>" not in out and "<div>" not in out


def test_footnotes_inline_and_notes_section():
    out = render_with_notes(parse("正文[^1]\n\n[^1]: 注文内容\n"))
    assert "正文[1]" in out
    assert "注：" in out and "[1] 注文内容" in out


def test_render_text_ends_with_single_newline():
    assert _text("段落\n").endswith("段落\n")
    assert not _text("段落\n").endswith("\n\n")
    assert _text("") == ""


def test_txt_legacy_keeps_literal_markdown():
    """旧剥壳渲染是「TXT (Legacy)」的基准：表格仍是字面 ``| a | b |``。"""
    from src.content.frontmatter import md_to_text
    out = md_to_text("| A | B |\n| --- | --- |\n| a1 | b1 |\n")
    assert "| A | B |" in out


# --------------------------------------------------------------------------- #
# TXT 双路：新渲染器与 Legacy 都在模块表里，产出各自可辨识
# --------------------------------------------------------------------------- #

_TXT_SAMPLE = ("---\ntitle: 章\n---\n"
               "# 小标题\n\n"
               "| A | B |\n| --- | --- |\n| a1 | b1 |\n\n"
               "[外链](https://example.com/a) 正文[^1]\n\n"
               "[^1]: 注文\n")


def _txt_groups() -> list[dict]:
    from src.core.types import Chapter
    ch = Chapter.from_raw("0001/0001", _TXT_SAMPLE)
    return [{"key": "", "chain": [], "chapters": [ch],
             "emit_volume": False, "volume_body": ""}]


def test_txt_modules_registered():
    from src.module.registry import get_module
    new = get_module("txt-render")
    old = get_module("txt-render-legacy")
    assert new.manifest.name == "txt-render"
    assert old.manifest.name == "txt-render-legacy"
    assert new is not old


def test_txt_two_paths_differ():
    """新路结构化输出，legacy 保持 Markdown 原文观感。"""
    from src.builtins.export import _txt_body, _txt_body_legacy

    new = _txt_body(None, _txt_groups(), {"encoding": "utf-8"})
    old = _txt_body_legacy(None, _txt_groups(), {"encoding": "utf-8"})

    assert "A\tB" in new and "a1\tb1" in new        # 表格 → 制表符
    assert "| A | B |" in old and "| --- |" in old  # legacy 保留字面管道行
    assert "https://example.com/a" not in new       # 链接只留文字
    assert "[1] 注文" in new                        # 脚注在文末成注区
    assert "小标题" in new and "小标题" in old
