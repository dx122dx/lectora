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
