# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""导出 render 模块：`params_schema` 声明（UI 选项表的唯一来源）+ PDF 字体解析。

口径：
    - `enum`    = 闭合取值（模块只认这几个值）；
    - `examples`= 建议值（可选可自定义，**不构成能力上限**）；
    - `examples_from` = 建议值的来源内部 URI（如本机字体清单）；
    - `default` = 缺省值（与 render 内部的兜底一致）。
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from lectora.components.content.library import ChainNode
from lectora.components.module.builtins.export import VolumeGroup
from lectora.components.module.registry import ModuleRegistry


def _chain_node(title: str = "", *, is_volume: bool = False) -> ChainNode:
    return {"name": "", "title": title, "path": "",
            "is_volume": is_volume, "source": ""}


def _props(name: str) -> dict:
    schema = ModuleRegistry().get(name).manifest.params_schema
    assert schema is not None
    return schema["properties"]


class TestTxtRenderSchema:
    def test_encoding_is_open(self):
        enc = _props("txt-render")["encoding"]
        assert enc["type"] == "string"
        assert enc["default"] == "utf-8"
        assert "gbk" in enc["examples"]       # 建议值
        assert "enum" not in enc              # 任意 Python 编解码名都能写


class TestDocxRenderSchema:
    def test_page_size_is_closed_enum(self):
        page = _props("docx-render")["page_size"]
        assert page["enum"] == ["A4", "A5", "B5", "16K"]   # 与 _PAGE_SIZES 一致
        assert page["default"] == "A4"

    def test_defaults_match_render_fallbacks(self):
        props = _props("docx-render")
        assert props["size_pt"]["default"] == 12
        assert props["line_height"]["default"] == 1.5
        assert props["columns"]["default"] == 1
        assert props["margin_left_cm"]["default"] == 3.0
        assert props["header"]["default"] is True
        assert props["page_numbers"]["default"] is True
        assert props["warm_images"]["default"] is True

    def test_schema_covers_user_params(self):
        m = ModuleRegistry().get("docx-render").manifest
        assert set(m.user_params) <= set(_props("docx-render"))


class TestPdfRenderSchema:
    def test_schema_covers_user_params(self):
        m = ModuleRegistry().get("pdf-render").manifest
        assert set(m.user_params) <= set(_props("pdf-render"))

    def test_page_size_is_closed_enum(self):
        assert _props("pdf-render")["page_size"]["enum"] == \
            ["A4", "A5", "B5", "16K"]
        # PDF 不支持分栏（user_params 里没有 columns）
        assert "columns" not in _props("pdf-render")


class TestFontExamplesSource:
    """字体候选值来自 schema 声明的本机清单（不是写死的枚举）。"""

    @pytest.mark.parametrize("name", ["docx-render", "pdf-render"])
    def test_font_examples_from_local_fonts(self, name):
        font = _props(name)["font"]
        assert font["examples_from"] == "get://fonts/local"
        assert "enum" not in font          # 族名开放：任意族名 / 路径都行
        assert "examples" not in font      # 清单不在 manifest 里写死

    def test_render_without_font_has_no_source(self):
        assert "font" not in _props("txt-render")
        assert "font" not in _props("epub-render")


class TestEpubRenderSchema:
    def test_only_warm_images(self):
        assert list(_props("epub-render")) == ["warm_images"]
        assert _props("epub-render")["warm_images"]["default"] is True


class TestTxtRenderEncoding:
    """TXT 编码：开放取值，但要在渲染前把"不存在的 codec"挡下来。"""

    def test_bad_encoding_fails_before_render(self):
        from lectora.components.module.builtins.export import _run_txt_render
        from lectora.components.module.bundle import Bundle, BundleGroup
        ctx: Any = SimpleNamespace(params={"encoding": "nope-8"}, out_name="x")
        with pytest.raises(ValueError, match="未知编码"):
            _run_txt_render(BundleGroup(items=[],
                                        meta={"kind": "builtin:chapter"}), ctx)


class TestPdfFontResolution:
    """font 选项 → ``(font-family, 文件)``：本机族名优先，再者跨平台候选。"""

    @staticmethod
    def _no_local(monkeypatch):
        from lectora.components.resource import fonts
        monkeypatch.setattr(fonts, "find_font_file", lambda family: None)

    def test_local_family_hit(self, monkeypatch):
        from lectora.components.module.builtins import export
        from lectora.components.resource import fonts
        monkeypatch.setattr(
            fonts, "find_font_file",
            lambda family: ("Microsoft YaHei", "C:/f/msyh.ttc"))
        assert export._resolve_pdf_font("微软雅黑") == (
            "Microsoft YaHei", "C:/f/msyh.ttc")

    def test_explicit_path(self, tmp_path):
        from lectora.components.module.builtins import export
        p = tmp_path / "My Font.ttf"
        p.write_bytes(b"x")
        assert export._resolve_pdf_font(str(p)) == ("MyFont", str(p))

    def test_missing_path_raises(self, tmp_path):
        from lectora.components.module.builtins import export
        with pytest.raises(FileNotFoundError):
            export._resolve_pdf_font(str(tmp_path / "nope.ttf"))

    def test_cid_builtin_still_reachable(self, monkeypatch):
        """两个无文件的 CID 内置字体不能被本机清单挡掉。"""
        from lectora.components.module.builtins import export
        self._no_local(monkeypatch)
        assert export._resolve_pdf_font("内置宋体 (CID STSong-Light)") == (
            "STSong-Light", "")

    def test_unknown_falls_back_to_sans(self, monkeypatch):
        from lectora.components.module.builtins import export
        self._no_local(monkeypatch)
        assert export._resolve_pdf_font("No Such Font") == ("sans-serif", "")

    def test_empty_means_renderer_default(self, monkeypatch):
        """没指定字体 → 渲染器默认（sans-serif），不写死任何字体名。"""
        from lectora.components.module.builtins import export
        self._no_local(monkeypatch)
        assert export._resolve_pdf_font("") == ("sans-serif", "")
        assert export._resolve_pdf_font("   ") == ("sans-serif", "")


class TestDocxFontApplication:
    """没指定字体 = 不写字体（交给 Word 默认）；指定时才写 name + eastAsia。"""

    @staticmethod
    def _run(font: str, size=None):
        from docx import Document
        from lectora.components.module.builtins.export import _run_font
        run = Document().add_paragraph().add_run("x")
        _run_font(run, font, size)
        return run

    def test_empty_font_leaves_run_untouched(self):
        run = self._run("")
        assert run.font.name is None
        assert run._element.xpath("./w:rPr/w:rFonts") == []

    def test_font_written_with_east_asian(self):
        from docx.oxml.ns import qn
        run = self._run("宋体", 12)
        assert run.font.name == "宋体"
        rfonts = run._element.xpath("./w:rPr/w:rFonts")
        assert rfonts and rfonts[0].get(qn("w:eastAsia")) == "宋体"
        assert run.font.size is not None and run.font.size.pt == 12


# --------------------------------------------------------------------------- #
# 控制字符清洗（XML 非法字符不得进入 XML 系出口）
# --------------------------------------------------------------------------- #

# 实测真实语料里出现过的三类：\x02 / \x0c / \x1f。
_CTRL = "\x02\x0c\x1f"


def _assert_ctrl_cleaned(out: str) -> None:
    """断言「控制字符不再出现 + 文字没丢」。

    不断言文字紧邻：``\\x0c`` 在 CommonMark 里算空白，解析器会把它折成换行
    （``正文\\x02\\x0c\\x1f段落`` → ``正文`` 换行 ``段落``），这是解析层的既定
    行为；清洗的硬约束是这些字符绝不能进 XML 系出口。
    """
    assert all(c not in out for c in "".join(_CTRL))
    assert "正文" in out and "段落" in out


class _FakeAssetStore:
    """docx / epub 渲染只用到这几个入口（预热提交 / 等待 / 同步解析）。"""

    def __init__(self):
        self.failed_count = 0

    def expand(self, src, token=None):
        return []

    def submit(self, urls):
        return 0

    def wait(self, urls):
        return None

    def local(self, src, token=None, allow_download=False) -> Any:
        return None

    def render_markdown(self, md_text, token=None, *, allow_download=True,
                        stream=False) -> str:
        from lectora.lib.markdown import parse_safe, render_html

        return render_html(parse_safe(md_text))


def _group_for(chapter, volume_title: str = "") -> list[VolumeGroup]:
    """手工构造 ``_write_docx`` 需要的分卷组（不经 VFS 扫描分卷）。"""
    vol_node = _chain_node(
        volume_title, is_volume=True) if volume_title else _chain_node()
    return [{
        "key": "",
        "chain": [_chain_node("根"), vol_node] if volume_title else [],
        "chapters": [chapter],
        "volume_node": vol_node,
        "volume_rel": "",
        "emit_volume": False,
        "volume_body": "",
    }]


class _ChapterStub:
    """``_txt_body`` 只读这几个属性（不碰 VFS / 图片）。"""

    def __init__(self, text: str):
        self.rel = "0001/0001"
        self.raw = text
        self.display_title = "标题"
        self.body = text


class TestXmlSafeTextOutlets:
    """PDF / EPUB 的 HTML 出口：转义与渲染入口都要剔除控制字符。"""

    def test_esc_strips_control_chars(self):
        from lectora.components.module.builtins.export import _esc
        assert _esc(f"卷{_CTRL}名") == "卷名"
        assert _esc(f"<b>{_CTRL}</b>") == "&lt;b&gt;&lt;/b&gt;"

    def test_render_markdown_strips_control_chars(self, tmp_path: Path):
        from lectora.components.resource.asset import AssetStore
        from tests.support import make_registry

        store = AssetStore(tmp_path / "assets", make_registry())
        html_out = store.render_markdown(f"正文{_CTRL}段落", stream=True)
        _assert_ctrl_cleaned(html_out)

    def test_export_side_render_strips_control_chars(self, tmp_path: Path):
        """导出分支：正文清洗 + 缺图占位。"""
        from lectora.components.resource.asset import AssetStore
        from tests.support import make_registry

        store = AssetStore(tmp_path / "assets", make_registry())
        html_out = store.render_markdown(
            f"正文{_CTRL}段落\n\n![图{_CTRL}注](assets/nope.png)",
            allow_download=False)
        _assert_ctrl_cleaned(html_out)
        assert "img-missing" in html_out

    def test_txt_path_keeps_raw_chars(self):
        """纯文本不进 XML 系，不过 ``xml_safe``：``\\x02`` 原样留在输出里。"""
        from lectora.components.module.builtins.export import _txt_body
        ch = _ChapterStub(f"正文{_CTRL}段落")
        groups = cast(list[VolumeGroup], [
            {"key": "", "chain": [], "chapters": [ch], "emit_volume": False}])
        body = _txt_body(cast(Any, None), groups, {"encoding": "utf-8"})
        assert "\x02" in body
        assert "正文" in body and "段落" in body


class TestDocxXmlSafe:
    """含控制字符的章节要能导出 docx（直接 ``add_run`` 会抛 ValueError）。"""

    @staticmethod
    def _chapter() -> object:
        from lectora.components.content.model import Chapter
        # 直接给 title / body：前端 matter 的 YAML 解析器本身拒绝控制字符，
        # 而缺陷来自正文与标题里的字符（语料原文即如此）。
        return Chapter(rel="0001/0001", title=f"章{_CTRL}标题",
                       body=(f"正文{_CTRL}段落\n\n前\t后\n\n"
                             f"![图{_CTRL}注](assets/nope.png)"))

    def _export(self, tmp_path, volume_title: str = ""):
        from docx import Document
        from lectora.components.module.builtins.export import _write_docx

        lib: Any = SimpleNamespace(asset_store=_FakeAssetStore())
        target = tmp_path / "out.docx"
        _write_docx(lib, _group_for(self._chapter(), volume_title),
                    {"warm_images": False}, target, ctx=None)
        return Document(str(target)), target

    def test_control_chars_stripped(self, tmp_path):
        import re

        doc, target = self._export(tmp_path, volume_title=f"卷{_CTRL}名")
        assert target.is_file()
        text = "\n".join(p.text for p in doc.paragraphs)
        assert all(c not in text for c in "".join(_CTRL))
        assert "正文" in text and "段落" in text    # 正文段（\x0c 被解析器折成换行）
        assert "〔0001〕 章标题" in text            # 章节标题
        assert re.search(r"\[图片：图\s?注\]", text)  # 缺图占位（alt 里的字符已剔除）
        assert "前\t后" in text                    # 合法空白保留

    def test_header_text_cleaned(self, tmp_path):
        doc, _ = self._export(tmp_path, volume_title=f"卷{_CTRL}名")
        assert doc.sections[0].header.paragraphs[0].text == "卷名"


def _multi_group(n_chapters: int, n_lines: int) -> list[VolumeGroup]:
    """每章一组（一组 = 一节），用于验证跨分节的插入位置。

    正文用**空行**分隔（``\\n\\n``）：Markdown 里单个换行是段内软换行，
    空行才是段落边界。
    """
    from lectora.components.content.model import Chapter

    out: list[VolumeGroup] = []
    for i in range(n_chapters):
        ch = Chapter(rel=f"0001/{i:04d}", title=f"章{i}",
                     body="\n\n".join(f"段{i}-{j}" for j in range(n_lines)))
        vol = _chain_node(f"卷{i}", is_volume=True)
        out.append({
            "key": f"v{i}",
            "chain": [_chain_node("根"), vol],
            "chapters": [ch],
            "volume_node": vol,
            "volume_rel": f"v{i}",
            "emit_volume": False,
            "volume_body": "",
        })
    return out


class TestDocxParagraphInsertion:
    """段落走 O(1) 工厂：插入位置语义与 ``doc.add_paragraph()`` 一致。

    只断言结构不变量（哨兵 sectPr 的位置、段落数、跨分节顺序），不对耗时
    做断言 —— 计时对账在代码库外一次性完成，避免用例随机器抖动。
    """

    N_LINES = 1000

    def _write(self, tmp_path, n_chapters: int = 2):
        from docx import Document

        from lectora.components.module.builtins.export import _write_docx

        lib: Any = SimpleNamespace(asset_store=_FakeAssetStore())
        target = tmp_path / "big.docx"
        _write_docx(lib, _multi_group(n_chapters, self.N_LINES),
                    {"warm_images": False}, target, ctx=None)
        return Document(str(target)), target

    def test_sectpr_stays_the_last_body_child(self, tmp_path):
        from docx.oxml.ns import qn

        doc, target = self._write(tmp_path)
        assert target.is_file()
        body = doc.element.body
        assert body[-1].tag == qn("w:sectPr")
        assert body.find(qn("w:sectPr")) is body[-1]     # 唯一 body 级哨兵

    def test_paragraph_count_and_order(self, tmp_path):
        doc, _ = self._write(tmp_path)
        n = self.N_LINES
        # 2 个章节标题 + 2×n 正文段 + 1 个分节产生的段落
        assert len(doc.paragraphs) == 2 + 2 * n + 1
        texts = [p.text for p in doc.paragraphs]
        assert texts[0] == "〔0000〕 章0"
        assert texts[1] == "段0-0"
        assert "〔0001〕 章1" in texts
        assert texts.index("段0-0") < texts.index("〔0001〕 章1")

    def test_last_section_gets_its_paragraphs(self, tmp_path):
        """``add_section`` 之后新段落仍插在哨兵之前（落在最后一节里）。"""
        from docx.oxml.ns import qn

        doc, _ = self._write(tmp_path)
        body = doc.element.body
        sect = body.find(qn("w:sectPr"))
        assert body.index(doc.paragraphs[-1]._element) < body.index(sect)
        assert doc.paragraphs[-1].text == f"段1-{self.N_LINES - 1}"


class TestDocxRealStructure:
    """正文经节点树渲染：表格 / 列表 / 标题 / 超链接是真 Word 结构。"""

    @staticmethod
    def _chapter():
        from lectora.components.content.model import Chapter
        return Chapter(rel="0001/0001", title="章", body=(
            "# 小标题\n\n"
            "| A | B |\n| --- | --- |\n| a1 | b1 |\n\n"
            "- 甲\n- 乙\n\n"
            "> 引用一行\n\n"
            "[外链](https://example.com/a)\n"))

    def test_structure_written(self, tmp_path):
        from docx import Document
        from docx.oxml.ns import qn

        from lectora.components.module.builtins.export import _write_docx

        lib: Any = SimpleNamespace(asset_store=_FakeAssetStore())
        target = tmp_path / "struct.docx"
        _write_docx(lib, _group_for(self._chapter()),
                    {"warm_images": False}, target, ctx=None)
        doc = Document(str(target))

        assert [[c.text for c in r.cells] for r in doc.tables[0].rows] == \
            [["A", "B"], ["a1", "b1"]]
        texts = [p.text for p in doc.paragraphs]
        styles = [str(p.style.name) if p.style is not None else ""
                  for p in doc.paragraphs]
        assert "小标题" in texts
        assert any(s.startswith("Heading") for s in styles)
        assert "List Bullet" in styles
        assert "Quote" in styles
        assert not any("| --- |" in t for t in texts)      # 不再是原文照抄
        assert doc.element.body[-1].tag == qn("w:sectPr")


class TestEpubXmlSafe:
    """EPUB 的书名元数据 / 卷章标题 / 正文都不得夹带控制字符。"""

    def test_control_chars_stripped(self, tmp_path):
        import zipfile

        from lectora.components.module.builtins.export import _write_epub
        from lectora.components.content.model import Chapter

        vol_node = _chain_node(f"卷{_CTRL}名", is_volume=True)
        ch = Chapter(rel="0001/0001", title=f"章{_CTRL}标题",
                     body=f"正文{_CTRL}段落\n")
        groups: list[VolumeGroup] = [{
            "key": "v1",
            "chain": [_chain_node("根"), vol_node],
            "chapters": [ch],
            "volume_node": vol_node,
            "volume_rel": "v1",
            "emit_volume": True,
            "volume_body": f"卷{_CTRL}前言\n",
        }]
        content = tmp_path / "content"
        content.mkdir()
        lib: Any = SimpleNamespace(asset_store=_FakeAssetStore(),
                              content_dir=content)
        target = tmp_path / "out.epub"
        _write_epub(lib, groups, {"warm_images": False}, target, ctx=None)
        assert target.is_file()

        with zipfile.ZipFile(target) as zf:
            blob = "".join(zf.read(n).decode("utf-8", "replace")
                           for n in zf.namelist())
        _assert_ctrl_cleaned(blob)
        assert "卷名" in blob


# --------------------------------------------------------------------------- #
# docx：图片分支与导出档位
# --------------------------------------------------------------------------- #

def _png_1x1() -> bytes:
    """最小合法 PNG（1×1 红点）：给"图片真的存在"那条分支用。"""
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)   # 1×1、8 位、真彩
    body = zlib.compress(b"\x00\xff\x00\x00")             # 行过滤器 + 一个红点
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr) + chunk(b"IDAT", body) + chunk(b"IEND", b""))


class _StubAsset:
    """``AssetStore.local`` 的返回物：渲染只用到 exists / read_bytes。"""

    def __init__(self, data: bytes):
        self._data = data

    def exists(self) -> bool:
        return True

    def read_bytes(self) -> bytes:
        return self._data


class _PngAssetStore(_FakeAssetStore):
    """``local()`` 命中一张 1×1 PNG（走 add_picture 分支）。"""

    def local(self, src, token=None, allow_download=False):
        return _StubAsset(_png_1x1())


class _BadAssetStore(_FakeAssetStore):
    """``local()`` 命中但字节不是图片（走 add_picture 的失败兜底）。"""

    def local(self, src, token=None, allow_download=False):
        return _StubAsset(b"not an image")


class TestDocxImageBranch:
    """有图写成图片（12cm、居中、灰色题注），坏图退化成缺图占位。"""

    @staticmethod
    def _chapter():
        from lectora.components.content.model import Chapter
        return Chapter(rel="0001/0001", title="章", body="正文\n\n![图注](a/x.png)\n")

    def _export(self, tmp_path, store):
        from docx import Document

        from lectora.components.module.builtins.export import _write_docx

        lib: Any = SimpleNamespace(asset_store=store)
        target = tmp_path / "img.docx"
        _write_docx(lib, _group_for(self._chapter()),
                    {"warm_images": False}, target, ctx=None)
        return Document(str(target))

    def test_picture_written_at_12cm_with_caption(self, tmp_path):
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Cm, Pt, RGBColor

        doc = self._export(tmp_path, _PngAssetStore())
        assert len(doc.inline_shapes) == 1
        assert int(doc.inline_shapes[0].width) == int(Cm(12))

        paras = list(doc.paragraphs)
        holders = [p for p in paras if p._element.xpath(".//w:drawing")]
        assert len(holders) == 1
        assert holders[0].alignment == WD_ALIGN_PARAGRAPH.CENTER

        caption = paras[paras.index(holders[0]) + 1]
        assert caption.text == "图注"
        assert caption.alignment == WD_ALIGN_PARAGRAPH.CENTER
        run = caption.runs[0]
        assert run.font.size == Pt(9)                    # 12pt × 0.75
        assert run.font.color.rgb == RGBColor(0x88, 0x88, 0x88)
        assert not any("图片：" in p.text for p in paras)

    def test_broken_bytes_fall_back_to_placeholder(self, tmp_path):
        doc = self._export(tmp_path, _BadAssetStore())
        texts = [p.text for p in doc.paragraphs]
        assert "[图片：图注]" in texts
        assert len(doc.inline_shapes) == 0


class TestDocxOptions:
    """导出档位：分栏 / 页眉 / 页码 / 页面尺寸与页边距。"""

    @staticmethod
    def _export(tmp_path, opts: dict):
        from docx import Document

        from lectora.components.module.builtins.export import _write_docx
        from lectora.components.content.model import Chapter

        ch = Chapter(rel="0001/0001", title="章", body="正文\n")
        lib: Any = SimpleNamespace(asset_store=_FakeAssetStore())
        target = tmp_path / "opts.docx"
        _write_docx(lib, _group_for(ch), {"warm_images": False, **opts},
                    target, ctx=None)
        return Document(str(target))

    def test_columns(self, tmp_path):
        from docx.oxml.ns import qn

        cols = self._export(tmp_path, {"columns": 2}) \
            .sections[0]._sectPr.xpath("./w:cols")[0]
        assert cols.get(qn("w:num")) == "2"
        assert cols.get(qn("w:space")) == "425"

    def test_single_column_keeps_template_once(self, tmp_path):
        from docx.oxml.ns import qn

        cols = self._export(tmp_path, {"columns": 1}) \
            .sections[0]._sectPr.xpath("./w:cols")[0]
        assert cols.get(qn("w:num")) == "1"

    def test_header_reference_toggles(self, tmp_path):
        on = self._export(tmp_path, {"header": True})
        assert on.sections[0]._sectPr.xpath("./w:headerReference") != []
        off = self._export(tmp_path, {"header": False})
        assert off.sections[0]._sectPr.xpath("./w:headerReference") == []

    def test_page_numbers_field_toggles(self, tmp_path):
        on = self._export(tmp_path, {})
        assert on.sections[0]._sectPr.xpath("./w:footerReference") != []
        instr = [t.text or "" for p in on.sections[0].footer.paragraphs
                 for t in p._element.xpath(".//w:instrText")]
        assert any("PAGE" in t for t in instr)

        off = self._export(tmp_path, {"page_numbers": False})
        assert off.sections[0]._sectPr.xpath("./w:footerReference") == []

    def test_page_size_and_margins(self, tmp_path):
        """尺寸/页边距落在 XML 的 twips 上，读回值与 Mm 相差不超过 1 twip。"""
        from docx.shared import Mm

        sec = self._export(tmp_path, {
            "page_size": "A5",
            "margin_top_cm": 1.0, "margin_bottom_cm": 1.5,
            "margin_left_cm": 2.0, "margin_right_cm": 0.5,
        }).sections[0]

        def near(actual, mm: float) -> bool:
            return abs(int(actual) - int(Mm(mm))) <= 635   # 1 twip = 635 EMU

        assert near(sec.page_width, 148)
        assert near(sec.page_height, 210)
        assert near(sec.top_margin, 10)
        assert near(sec.bottom_margin, 15)
        assert near(sec.left_margin, 20)
        assert near(sec.right_margin, 5)


# --------------------------------------------------------------------------- #
# Windows：weasyprint 的 GTK DLL 目录
# （Python 3.8+ 起 DLL 依赖解析不看 PATH，只认 os.add_dll_directory 登记的目录）
# --------------------------------------------------------------------------- #

class TestWeasyprintDllDirs:
    """``_prepare_weasyprint``：从环境变量 / PATH 认出 GTK 的 bin 目录。"""

    @staticmethod
    def _fake_gtk(tmp_path, monkeypatch, *, env_dir: bool) -> str:
        monkeypatch.delenv("WEASYPRINT_DLL_DIRECTORIES", raising=False)
        gtk = tmp_path / "gtk"
        gtk.mkdir()
        (gtk / "libgobject-2.0-0.dll").write_bytes(b"")   # 认目录只看它在不在
        if env_dir:
            monkeypatch.setenv("WEASYPRINT_DLL_DIRECTORIES", str(gtk))
        else:
            monkeypatch.setenv("PATH", str(gtk))
        return str(gtk)

    def test_from_env_var(self, tmp_path, monkeypatch):
        if os.name != "nt":
            pytest.skip("Windows 专属（os.add_dll_directory）")
        from lectora.components.module.builtins.export import _prepare_weasyprint
        assert self._fake_gtk(tmp_path, monkeypatch, env_dir=True) \
            in _prepare_weasyprint()

    def test_falls_back_to_path(self, tmp_path, monkeypatch):
        """装了 GTK runtime 但没设环境变量时，从 PATH 里认。"""
        if os.name != "nt":
            pytest.skip("Windows 专属（os.add_dll_directory）")
        from lectora.components.module.builtins.export import _prepare_weasyprint
        assert self._fake_gtk(tmp_path, monkeypatch, env_dir=False) \
            in _prepare_weasyprint()

    def test_dir_without_dll_ignored(self, tmp_path, monkeypatch):
        """目录里没有 GTK → 不登记（免得把无关目录塞进 DLL 搜索路径）。"""
        if os.name != "nt":
            pytest.skip("Windows 专属（os.add_dll_directory）")
        from lectora.components.module.builtins.export import _prepare_weasyprint
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.delenv("WEASYPRINT_DLL_DIRECTORIES", raising=False)
        monkeypatch.setenv("PATH", str(empty))
        assert _prepare_weasyprint() == ()
