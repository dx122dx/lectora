# -*- coding: utf-8 -*-
"""导出 render 模块：`params_schema` 声明（UI 选项表的唯一来源）+ PDF 字体解析。

口径：
    - `enum`    = 闭合取值（模块只认这几个值）；
    - `examples`= 建议值（可选可自定义，**不构成能力上限**）；
    - `examples_from` = 建议值的来源内部 URI（如本机字体清单）；
    - `default` = 缺省值（与 render 内部的兜底一致）。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.module.registry import get_module


def _props(name: str) -> dict:
    return get_module(name).manifest.params_schema["properties"]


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
        m = get_module("docx-render").manifest
        assert set(m.user_params) <= set(m.params_schema["properties"])


class TestPdfRenderSchema:
    def test_schema_covers_user_params(self):
        m = get_module("pdf-render").manifest
        assert set(m.user_params) <= set(m.params_schema["properties"])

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
        from src.builtins.export import _run_txt_render
        from src.core.types import Bundle
        ctx = SimpleNamespace(params={"encoding": "nope-8"}, out_name="x")
        with pytest.raises(ValueError, match="未知编码"):
            _run_txt_render(Bundle(data=[]), ctx)


class TestPdfFontResolution:
    """font 选项 → ``(font-family, 文件)``：本机族名优先，再者跨平台候选。"""

    @staticmethod
    def _no_local(monkeypatch):
        from src.resource import fonts
        monkeypatch.setattr(fonts, "find_font_file", lambda family: None)

    def test_local_family_hit(self, monkeypatch):
        from src.builtins import export
        from src.resource import fonts
        monkeypatch.setattr(
            fonts, "find_font_file",
            lambda family: ("Microsoft YaHei", "C:/f/msyh.ttc"))
        assert export._resolve_pdf_font("微软雅黑") == (
            "Microsoft YaHei", "C:/f/msyh.ttc")

    def test_explicit_path(self, tmp_path):
        from src.builtins import export
        p = tmp_path / "My Font.ttf"
        p.write_bytes(b"x")
        assert export._resolve_pdf_font(str(p)) == ("MyFont", str(p))

    def test_missing_path_raises(self, tmp_path):
        from src.builtins import export
        with pytest.raises(FileNotFoundError):
            export._resolve_pdf_font(str(tmp_path / "nope.ttf"))

    def test_cid_builtin_still_reachable(self, monkeypatch):
        """两个无文件的 CID 内置字体不能被本机清单挡掉。"""
        from src.builtins import export
        self._no_local(monkeypatch)
        assert export._resolve_pdf_font("内置宋体 (CID STSong-Light)") == (
            "STSong-Light", "")

    def test_unknown_falls_back_to_sans(self, monkeypatch):
        from src.builtins import export
        self._no_local(monkeypatch)
        assert export._resolve_pdf_font("No Such Font") == ("sans-serif", "")

    def test_empty_means_renderer_default(self, monkeypatch):
        """没指定字体 → 渲染器默认（sans-serif），不写死任何字体名。"""
        from src.builtins import export
        self._no_local(monkeypatch)
        assert export._resolve_pdf_font("") == ("sans-serif", "")
        assert export._resolve_pdf_font("   ") == ("sans-serif", "")


class TestDocxFontApplication:
    """没指定字体 = 不写字体（交给 Word 默认）；指定时才写 name + eastAsia。"""

    @staticmethod
    def _run(font: str, size=None):
        from docx import Document
        from src.builtins.export import _run_font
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

    def local(self, src, token=None, allow_download=False):
        return None


def _group_for(chapter, volume_title: str = "") -> list[dict]:
    """手工构造 ``_write_docx`` 需要的分卷组（不经 VFS 扫描分卷）。"""
    vol_node = ({"title": volume_title, "is_volume": True}
                if volume_title else {})
    return [{
        "key": "",
        "chain": [{"title": "根"}, vol_node] if volume_title else [],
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
        from src.builtins.export import _esc
        assert _esc(f"卷{_CTRL}名") == "卷名"
        assert _esc(f"<b>{_CTRL}</b>") == "&lt;b&gt;&lt;/b&gt;"

    def test_render_markdown_strips_control_chars(self):
        from src.resource.render import render_markdown
        html_out = render_markdown(f"正文{_CTRL}段落", stream=True)
        assert "正文段落" in html_out
        assert all(c not in html_out for c in "".join(_CTRL))

    def test_txt_path_keeps_raw_chars(self):
        """纯文本不进 XML 系，不过 ``xml_safe``：``\\x02`` 原样留在输出里。"""
        from src.builtins.export import _txt_body
        ch = _ChapterStub(f"正文{_CTRL}段落")
        body = _txt_body(None, [{"key": "", "chain": [], "chapters": [ch],
                                 "emit_volume": False}], {"encoding": "utf-8"})
        assert "\x02" in body
        assert "正文" in body and "段落" in body


class TestDocxXmlSafe:
    """含控制字符的章节要能导出 docx（此前 ``add_run`` 抛 ValueError）。"""

    @staticmethod
    def _chapter() -> object:
        from src.core.types import Chapter
        # 直接给 title / body：前端 matter 的 YAML 解析器本身拒绝控制字符，
        # 而缺陷来自正文与标题里的字符（语料原文即如此）。
        return Chapter(rel="0001/0001", title=f"章{_CTRL}标题",
                       body=(f"正文{_CTRL}段落\n\n前\t后\n\n"
                             f"![图{_CTRL}注](assets/nope.png)"))

    def _export(self, tmp_path, volume_title: str = ""):
        from docx import Document
        from src.builtins.export import _write_docx

        lib = SimpleNamespace(asset_store=_FakeAssetStore())
        target = tmp_path / "out.docx"
        _write_docx(lib, _group_for(self._chapter(), volume_title),
                    {"warm_images": False}, target, ctx=None)
        return Document(str(target)), target

    def test_control_chars_stripped(self, tmp_path):
        doc, target = self._export(tmp_path, volume_title=f"卷{_CTRL}名")
        assert target.is_file()
        text = "\n".join(p.text for p in doc.paragraphs)
        assert all(c not in text for c in "".join(_CTRL))
        assert "正文段落" in text                  # 正文段
        assert "〔0001〕 章标题" in text            # 章节标题
        assert "[图片：图注]" in text              # 缺图占位（alt 已清洗）
        assert "前\t后" in text                    # 合法空白保留

    def test_header_text_cleaned(self, tmp_path):
        doc, _ = self._export(tmp_path, volume_title=f"卷{_CTRL}名")
        assert doc.sections[0].header.paragraphs[0].text == "卷名"


def _multi_group(n_chapters: int, n_lines: int) -> list[dict]:
    """每章一组（一组 = 一节），用于验证跨分节的插入位置。"""
    from src.core.types import Chapter

    out: list[dict] = []
    for i in range(n_chapters):
        ch = Chapter(rel=f"0001/{i:04d}", title=f"章{i}",
                     body="\n".join(f"段{i}-{j}" for j in range(n_lines)))
        vol = {"title": f"卷{i}", "is_volume": True}
        out.append({
            "key": f"v{i}",
            "chain": [{"title": "根"}, vol],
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

        from src.builtins.export import _write_docx

        lib = SimpleNamespace(asset_store=_FakeAssetStore())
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


class TestEpubXmlSafe:
    """EPUB 的书名元数据 / 卷章标题 / 正文都不得夹带控制字符。"""

    def test_control_chars_stripped(self, tmp_path):
        import zipfile

        from src.builtins.export import _write_epub
        from src.core.types import Chapter

        vol_node = {"title": f"卷{_CTRL}名", "is_volume": True}
        ch = Chapter(rel="0001/0001", title=f"章{_CTRL}标题",
                     body=f"正文{_CTRL}段落\n")
        groups = [{
            "key": "v1",
            "chain": [{"title": "根"}, vol_node],
            "chapters": [ch],
            "volume_node": vol_node,
            "volume_rel": "v1",
            "emit_volume": True,
            "volume_body": f"卷{_CTRL}前言\n",
        }]
        content = tmp_path / "content"
        content.mkdir()
        lib = SimpleNamespace(asset_store=_FakeAssetStore(),
                              content_dir=content)
        target = tmp_path / "out.epub"
        _write_epub(lib, groups, {"warm_images": False}, target, ctx=None)
        assert target.is_file()

        with zipfile.ZipFile(target) as zf:
            blob = "".join(zf.read(n).decode("utf-8", "replace")
                           for n in zf.namelist())
        assert all(c not in blob for c in "".join(_CTRL))
        assert "正文段落" in blob
        assert "卷名" in blob
