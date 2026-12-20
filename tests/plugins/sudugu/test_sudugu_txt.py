# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""sudugu txt：分卷分章解析、章节缓存与取文。"""
from __future__ import annotations

import importlib.util
import json
import logging
import sys
import time
import types
from pathlib import Path

import pytest

from tests._paths import PLUGINS, ROOT
from lectora.components.content.vfs import VFS  # noqa: E402
from lectora.components.module import bundle as B  # noqa: E402
from lectora.utils.http import default_http  # noqa: E402
from tests.support import make_registry  # noqa: E402
from lectora.components.module.policy import RetryPolicy  # noqa: E402
from lectora.core.session import Session
from lectora.components.module.bundle import Bundle, BundleGroup  # noqa: E402
from lectora.facade import FacadeError
from lectora.components.module.context import ModuleContext, PluginContext  # noqa: E402
from lectora.components.module.module import Module  # noqa: E402
from lectora.components.pipeline.source import source_permissions  # noqa: E402
from lectora.components.resource.uri import Response

from tests.plugins.sudugu._sudugu_support import (  # noqa: F401
    BOOK_PAGE, CHAP_PAGE_1, CHAP_PAGE_2, CHAP_PAGE_2B, CHAP_PAGE_3, TXT_PAGE,
    _CN_NUM, _PLUG_DIR, _QUALIFIED, _SOURCE_PERMISSIONS,
    _book, _book_bundle, _cache_dir, _chapter_group, _chapters, _common,
    _ctx, _dir_group, _make_tmp, _toc, _txt, _txt_bytes, sdg_ctx,
)




# --------------------------------------------------------------------------- #
# 分包范围 / 切章
# --------------------------------------------------------------------------- #

class TestResolvePartRanges:
    def test_single_part_covers_whole_book(self):
        parts = [{"p": 1, "label": "整本.txt", "url": "/txt/?id=1&p=1"}]
        got, known = _txt.resolve_part_ranges(parts, 12)
        assert known is True
        assert got[0]["range"] == (1, 12)

    def test_multi_parts_with_labels(self):
        parts = [{"p": 1, "label": "x(1-500章).txt"},
                 {"p": 2, "label": "x(501-790章).txt"}]
        got, known = _txt.resolve_part_ranges(parts, 790)
        assert known is True
        assert [x["range"] for x in got] == [(1, 500), (501, 790)]

    def test_multi_parts_without_labels(self):
        parts = [{"p": 1, "label": "x.txt"}, {"p": 2, "label": "y.txt"}]
        got, known = _txt.resolve_part_ranges(parts, 100)
        assert known is False

    def test_range_clipped_to_toc(self):
        parts = [{"p": 1, "label": "x(1-500章).txt"}]
        got, _ = _txt.resolve_part_ranges(parts, 10)
        assert got[0]["range"] == (1, 10)


class TestCoveredIndices:
    def test_second_part_missing(self):
        parts = [{"p": 1, "range": (1, 500)},
                 {"p": 2, "range": (501, 790)}]
        got = _txt.covered_indices([parts[0]], 790, True)
        assert got == list(range(0, 500))

    def test_unknown_ranges_cover_all(self):
        assert _txt.covered_indices([{"range": (1, 5)}], 9, False) == \
            list(range(9))


class TestSplitLines:
    def test_all_found(self):
        titles = ["第一章", "第二章"]
        body = ("封面行\r\n\r\n第一章\r\n　　甲\r\n　　乙\r\n\r\n"
                "第二章\r\n　　丙\r\n")
        got = _txt.split_lines(body, titles, [0, 1])
        assert set(got) == {0, 1}
        assert _txt.lines_to_body(got[0]) == "甲\n\n乙"
        assert _txt.lines_to_body(got[1]) == "丙"

    def test_start_after_missing_part(self):
        """缺了第一个分包 → 从第二个分包的标题开始扫描。"""
        titles = ["第一章", "第二章", "第三章"]
        body = "第二章\r\n　　乙\r\n\r\n第三章\r\n　　丙\r\n"
        got = _txt.split_lines(body, titles, [1, 2])
        assert set(got) == {1, 2}
        assert _txt.lines_to_body(got[1]) == "乙"

    def test_repeated_token_in_body_not_treated_as_title(self):
        """正文里出现「第一章」字样不应被当成章节边界（整行相等才算）。"""
        titles = ["第一章"]
        body = "第一章\r\n　　他说：第一章最精彩\r\n　　继续"
        got = _txt.split_lines(body, titles, [0])
        assert len(got) == 1
        assert _txt.lines_to_body(got[0]) == "他说：第一章最精彩\n\n继续"

    def test_empty_covered_nothing(self):
        assert _txt.split_lines("随便什么", ["第一章"], []) == {}


class TestTitleSplitter:
    """流式切分器：任意分块（含 CRLF 跨界）结果与一次性 split_lines 等价。"""

    def _text(self) -> str:
        titles = [x["title"] for x in _toc(3)]
        return _txt_bytes(titles, {
            "第一章": "甲一\n甲二", "第二章": "乙一",
            "第三章": "丙一"}).decode("utf-8")

    def test_chunked_equals_whole(self):
        titles = [x["title"] for x in _toc(3)]
        text = self._text()
        whole = _txt.split_lines(text, titles, [0, 1, 2])
        assert whole
        for size in (1, 2, 3, 7, 64, 10_000):
            sp = _txt.TitleSplitter(titles, [0, 1, 2])
            for i in range(0, len(text), size):
                sp.feed(text[i:i + size])
            assert sp.finish() == whole, f"chunk={size}"

    def test_crlf_split_across_chunks(self):
        """逐字符喂入：CRLF 必然被切开，不能多出空行 / 吞掉换行。"""
        titles = ["第一章", "第二章"]
        text = "封面\r\n第一章\r\n　　甲一\r\n第二章\r\n　　乙一\r\n"
        sp = _txt.TitleSplitter(titles, [0, 1])
        for ch in text:
            sp.feed(ch)
        got = sp.finish()
        assert _txt.lines_to_body(got[0]) == "甲一"
        assert _txt.lines_to_body(got[1]) == "乙一"

    def test_finish_flushes_last_line_without_newline(self):
        sp = _txt.TitleSplitter(["第一章"], [0])
        sp.feed("第一章\n　　没有换行的结尾")
        assert _txt.lines_to_body(sp.finish()[0]) == "没有换行的结尾"


# --------------------------------------------------------------------------- #
# 单页 HTML 兜底
# --------------------------------------------------------------------------- #

class TestChapterHtml:
    def test_body(self):
        assert _chapters.extract_chapter_body(CHAP_PAGE_1) == [
            "网页第一页第一段。", "网页第一页第二段。"]

    def test_body_without_p_tags(self):
        html = ('<div class="container"><div class="con">'
                "裸文本第一行<br>裸文本第二行</div></div>")
        assert _chapters.extract_chapter_body(html) == ["裸文本第一行",
                                                        "裸文本第二行"]

    def test_script_removed(self):
        html = ('<div class="con"><p>正文。</p>'
                "<script>alert(1)</script></div>")
        assert _chapters.extract_chapter_body(html) == ["正文。"]

    def test_no_con_block(self):
        assert _chapters.extract_chapter_body("<div>随便</div>") == []

    def test_next_page(self):
        assert _chapters.extract_next_page(CHAP_PAGE_1) == "/51/92-2.html"

    def test_next_chapter_is_not_a_page(self):
        """「下一章」是下一章的入口 —— 不能当分页跟着走。"""
        assert _chapters.extract_next_page(CHAP_PAGE_2) == ""
        assert _chapters.is_page_of("/51/93.html", "/51/92-2.html") is False
        assert _chapters.is_page_of("/51/92-3.html", "/51/92-2.html") is True


# --------------------------------------------------------------------------- #
# split-txt / fill-chapters（离线端到端）
# --------------------------------------------------------------------------- #

def _make_tmp(tmp_path, *, toc, parts, downloaded, missing, all_known=True,
              chapters_text: dict[int, bytes] | None = None):
    root = Path(tmp_path) / "work"
    root.mkdir(parents=True, exist_ok=True)
    for i, data in (chapters_text or {}).items():
        (root / ("part-%04d.txt" % i)).write_bytes(data)
    meta = {
        "book": {"base_url": "https://www.sudugu",
                 "book_url": "https://www.sudugu/51/",
                 "title": "测试书", "author": "某某", "toc": toc,
                 "intro": "测试简介", "updated": "2026-09-03 06:31:42",
                 "cover": "/cover/51.jpg", "status": "已完结",
                 "category": "都市小说", "words": "12.3万字"},
        "parts": parts,
        "downloaded": downloaded,
        "missing": missing,
        "all_ranges_known": all_known,
        "covered": _txt.covered_indices(downloaded, len(toc), all_known),
    }
    (root / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return root


def _dir_group(root) -> BundleGroup:
    """交接目录组：一个 handoff 目录一个 Bundle。"""
    return BundleGroup(
        items=[Bundle(data=root, meta={"kind": B.BUILTIN_DIRECTORY})],
        meta={"kind": B.BUILTIN_DIRECTORY})


def _chapter_group(*chapters, **meta) -> BundleGroup:
    """章节组：批级注记（toc / missing / 书信息）落在组 meta 上。"""
    return BundleGroup(
        items=[Bundle(data=ch, meta={"kind": B.BUILTIN_CHAPTER})
               for ch in chapters],
        meta={"kind": B.BUILTIN_CHAPTER, **meta})


class TestSplitTxt:
    def test_happy_path(self, tmp_path):
        toc = _toc(3)
        text = _txt_bytes([x["title"] for x in toc], {
            "第一章": "甲一\n甲二", "第二章": "乙一", "第三章": "丙一"})
        root = _make_tmp(tmp_path, toc=toc,
                         parts=[{"p": 1, "range": (1, 3)}],
                         downloaded=[{"p": 1, "file": "part-0001.txt",
                                      "range": (1, 3)}],
                         missing=[], chapters_text={1: text})
        out = _txt.SPLIT_TXT.run(_dir_group(root), _ctx(tmp_path))
        chapters = [b.data for b in out.items]
        assert [c.rel for c in chapters] == ["0001", "0002", "0003", ""]
        assert [c.title for c in chapters] == [
            "第一章", "第二章", "第三章", "测试书"]
        assert "甲一" in chapters[0].body and "甲二" in chapters[0].body
        assert out.meta["missing"] == []
        assert chapters[0].author == "某某"
        # 末尾是书目根卷：front matter 只留 type/title，展示内容写在 --- 下方 body
        idx = chapters[-1]
        assert idx.is_volume is True
        assert idx.meta["type"] == "volume"
        assert idx.rel == ""
        assert idx.meta.get("title") == "测试书"
        assert idx.author == "某某"
        # 展示内容在 body（--- 下方），而非 front matter
        body = idx.body
        assert ("![封面](url-bases://assets/local/plugins/sudugu/"
                "urls.json$urls?path=cover/51.jpg)") in body
        assert "**作者**：某某" in body
        assert "**最后更新**：2026-09-03 06:31:42" in body
        assert "**状态**：已完结" in body
        assert "**分类**：都市小说" in body
        assert "**字数**：12.3万字" in body
        assert "## 简介" in body and "测试简介" in body
        assert "**来源**" not in body
        # front matter 不含这些展示字段
        assert "author" not in idx.meta
        assert "description" not in idx.meta

    def test_misaligned_aborts(self, tmp_path):
        """目录里有第三章，但第二个分包缺了它 → 必须报错，不能产出错版。"""
        toc = _toc(3)
        text = _txt_bytes(["第一章", "第二章"],
                          {"第一章": "甲一", "第二章": "乙一"})
        root = _make_tmp(tmp_path, toc=toc,
                         parts=[{"p": 1, "range": (1, 2)},
                                {"p": 2, "range": (3, 3)}],
                         downloaded=[{"p": 1, "file": "part-0001.txt",
                                      "range": (1, 2)}],
                         missing=[])
        # 只有分包 1 被标成已下载，但「已覆盖」里 hardcode 成三章 → 对齐失败
        (root / "meta.json").write_text(json.dumps({
            "book": {"base_url": "https://www.sudugu", "book_url": "",
                     "title": "测试书", "author": "某某", "toc": toc},
            "parts": [], "downloaded": [{"p": 1, "file": "part-0001.txt",
                                         "range": (1, 2)}],
            "missing": [], "all_ranges_known": True,
            "covered": [0, 1, 2],
        }, ensure_ascii=False), encoding="utf-8")
        (root / "part-0001.txt").write_bytes(text)
        with pytest.raises(RuntimeError, match="对齐失败"):
            _txt.SPLIT_TXT.run(_dir_group(root), _ctx(tmp_path))


class TestFillChapters:
    def test_no_missing_is_noop(self, tmp_path):
        ch = _txt.build_chapter("0001", "第一章", "某某", "甲一")
        group = _chapter_group(ch)
        got = _chapters.FILL_CHAPTERS.run(group, _ctx(tmp_path))
        assert got.items == group.items
        assert got.items[0] is group.items[0]      # 不复制项

    def test_keeps_volume_index(self, tmp_path, monkeypatch):
        """书目根卷（空 rel 的 volume）不是缺正文章节，应原样保留。"""
        pages = {"https://www.sudugu/51/90.html": CHAP_PAGE_1.encode("utf-8")}

        def _fake(url, *, policy, referer=None, **_kw):
            return pages[url], url

        monkeypatch.setattr(_common, "fetch_page", _fake)
        monkeypatch.setattr(_chapters, "decode_bytes", lambda b: b.decode(
            "utf-8"))

        vol = _txt.build_index({"base_url": "https://www.sudugu",
                                "book_url": "https://www.sudugu/51/",
                                "title": "测试书", "author": "某某",
                                "intro": "简介"})
        ch = _txt.build_chapter("0001", "第一章", "某某", "")
        group = _chapter_group(
            ch, vol, toc=_toc(1), missing=[0],
            base_url="https://www.sudugu",
            book_url="https://www.sudugu/51/", author="某某")
        got = _chapters.FILL_CHAPTERS.run(group, _ctx(tmp_path))
        assert [b.data.rel for b in got.items] == ["0001", ""]
        index = got.items[-1].data
        assert index.is_volume is True
        assert index.author == "某某"
        assert "## 简介" in index.body
        assert "简介" in index.body
        assert "网页第一页第一段。" in got.items[0].data.body

    def test_missing_and_html_fallback_off_raises(self, tmp_path):
        ch = _txt.build_chapter("0001", "第一章", "某某", "")
        group = _chapter_group(ch, toc=_toc(1), missing=[0],
                               base_url="https://x", book_url="",
                               author="某某")
        ctx = _ctx(tmp_path, params={"html_fallback": False})
        with pytest.raises(RuntimeError, match="html_fallback=false"):
            _chapters.FILL_CHAPTERS.run(group, ctx)

    def test_fills_from_html_pages(self, tmp_path, monkeypatch):
        """第 3 章缺正文 → 抓两页 HTML 合并成一章。"""
        pages = {
            "https://www.sudugu/51/92.html": CHAP_PAGE_1.encode("utf-8"),
            "https://www.sudugu/51/92-2.html": CHAP_PAGE_2.encode(
                "utf-8"),
        }
        seen: list[str] = []

        def _fake(url, *, policy, referer=None, **_kw):
            seen.append(url)
            return pages[url], url

        monkeypatch.setattr(_common, "fetch_page", _fake)
        monkeypatch.setattr(_chapters, "decode_bytes", lambda b: b.decode(
            "utf-8"))

        toc = _toc(3)
        group = _chapter_group(
            _txt.build_chapter("0001", "第一章", "某某", "甲一"),
            _txt.build_chapter("0002", "第二章", "某某", "乙一"),
            _txt.build_chapter("0003", "第三章", "某某", ""),
            toc=toc, missing=[2], base_url="https://www.sudugu",
            book_url="https://www.sudugu/51/", author="某某")
        got = _chapters.FILL_CHAPTERS.run(group, _ctx(tmp_path))
        assert got.meta["missing"] == []
        chapter = got.items[2].data
        assert "网页第一页第一段。" in chapter.body
        assert "网页第二页第一段。" in chapter.body
        assert seen[0].endswith("/51/92.html")
        assert seen[1].endswith("/51/92-2.html")

    def test_fills_three_pages(self, tmp_path, monkeypatch):
        """长章被切成 3 页：跟到下一章才停，三页正文合并成一章。"""
        pages = {
            "https://www.sudugu/51/92.html": CHAP_PAGE_1.encode("utf-8"),
            "https://www.sudugu/51/92-2.html": CHAP_PAGE_2B.encode(
                "utf-8"),
            "https://www.sudugu/51/92-3.html": CHAP_PAGE_3.encode(
                "utf-8"),
        }
        seen: list[str] = []

        def _fake(url, *, policy, referer=None, **_kw):
            seen.append(url)
            return pages[url], url

        monkeypatch.setattr(_common, "fetch_page", _fake)
        monkeypatch.setattr(_chapters, "decode_bytes", lambda b: b.decode(
            "utf-8"))

        toc = _toc(3)
        group = _chapter_group(
            _txt.build_chapter("0001", "第一章", "某某", "甲一"),
            _txt.build_chapter("0002", "第二章", "某某", "乙一"),
            _txt.build_chapter("0003", "第三章", "某某", ""),
            toc=toc, missing=[2], base_url="https://www.sudugu",
            book_url="https://www.sudugu/51/", author="某某")
        got = _chapters.FILL_CHAPTERS.run(group, _ctx(tmp_path))
        assert got.meta["missing"] == []
        body = got.items[2].data.body
        assert "网页第一页第一段。" in body
        assert "网页第二页第一段。" in body
        assert "网页第三页第一段。" in body
        assert seen[0].endswith("/51/92.html")
        assert seen[1].endswith("/51/92-2.html")
        assert seen[2].endswith("/51/92-3.html")

    def test_middle_page_failure_keeps_partial(self, tmp_path, monkeypatch):
        """长章中间某分页页抓失败：保留已抓页、不中止整本。"""
        pages = {
            "https://www.sudugu/51/92.html": CHAP_PAGE_1.encode("utf-8"),
        }

        def _fake(url, *, policy, referer=None, **_kw):
            if url.endswith("/92-2.html"):
                raise _common.FetchError("被限流")
            return pages[url], url

        monkeypatch.setattr(_common, "fetch_page", _fake)
        monkeypatch.setattr(_chapters, "decode_bytes", lambda b: b.decode(
            "utf-8"))

        toc = _toc(3)
        group = _chapter_group(
            _txt.build_chapter("0001", "第一章", "某某", "甲一"),
            _txt.build_chapter("0002", "第二章", "某某", "乙一"),
            _txt.build_chapter("0003", "第三章", "某某", ""),
            toc=toc, missing=[2], base_url="https://www.sudugu",
            book_url="https://www.sudugu/51/", author="某某")
        got = _chapters.FILL_CHAPTERS.run(group, _ctx(tmp_path))
        body = got.items[2].data.body
        assert "网页第一页第一段。" in body
        assert "网页第二页第一段。" not in body   # 中间页没抓到


# --------------------------------------------------------------------------- #
# get-txt：assets 缓存区（URI）/ 断点续传
# --------------------------------------------------------------------------- #

class TestCachePrefix:
    """缓存键 = 书籍 id（不是源名）。"""

    def test_keyed_by_book_id(self, tmp_path):
        a = _txt.cache_prefix(
            _ctx(tmp_path, source_ns="sudugu",
                 source_name="sudugu-51"), "51")
        b = _txt.cache_prefix(
            _ctx(tmp_path, source_ns="sudugu",
                 source_name="mydbook"), "51")
        assert a == b == "modules/sudugu:get-txt/cache/51"

    def test_requires_book_id(self, tmp_path):
        with pytest.raises(ValueError):
            _txt.cache_prefix(_ctx(tmp_path, source_name="sudugu-51"), "")

    def test_no_source_identity_falls_back(self, tmp_path):
        got = _txt.cache_prefix(_ctx(tmp_path), "51")
        assert got == "cache/sudugu/51"


class TestGetTxt:
    def _run(self, ctx, bundle, **params):
        ctx.params = params
        # 插件侧经 PluginContext 收窄可见面（非下划线能力才可达）。
        return _txt.GET_TXT.run(bundle, PluginContext(ctx))

    def test_happy_writes_staging(self, tmp_path, monkeypatch, sdg_ctx):
        calls = []

        def _fake(url, dest, **_kw):
            calls.append(url)
            dest.write(b"x" * 4096)      # dest 是 URI 句柄（open://…?mode=wb）
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        bundle = _book_bundle(n_parts=1, toc_len=3)
        out = self._run(sdg_ctx, bundle)
        handoff = out.data
        assert isinstance(handoff, Path) and handoff.is_dir()
        assert (handoff / "meta.json").is_file()
        assert (handoff / "part-0001.txt").is_file()
        meta = json.loads((handoff / "meta.json").read_text(encoding="utf-8"))
        assert meta["missing"] == []
        assert meta["covered"] == [0, 1, 2]
        assert len(meta["downloaded"]) == 1
        # 缓存落在本源 assets 区（不是 content/）
        cache = _cache_dir(tmp_path)
        assert (cache / "part-0001.txt").stat().st_size == 4096
        assert (cache / "meta.json").is_file()
        assert not (tmp_path / "content" / ".cache").exists()
        assert out.meta["cache"] == "modules/sudugu:get-txt/cache/51"

    def test_dual_track_progress(self, tmp_path, monkeypatch, sdg_ctx):
        """主轨 = 分包计数（depth 0），子轨 = 当前分包字节（depth 1）。"""
        events: list = []
        sdg_ctx.progress = events.append

        def _fake(url, dest, **kw):
            on_bytes = kw.get("on_bytes")
            if on_bytes:
                on_bytes(1024)
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        self._run(sdg_ctx, _book_bundle(n_parts=2, toc_len=4))

        heads = [(p.phase, p.depth) for p in events]
        assert ("progress", 0) in heads               # 主轨：分包下载
        assert heads.count(("done", 1)) == 2          # 每包收掉子轨
        assert any(p.depth == 1 and p.bytes_done == 1024 for p in events)
        main = [p for p in events
                if p.phase == "progress" and p.depth == 0]
        assert (main[-1].done, main[-1].total) == (2, 2)

    def test_cached_parts_do_not_open_lane(self, tmp_path, monkeypatch,
                                           sdg_ctx):
        """缓存命中只推进主轨，不产生子轨。"""
        def _fake(url, dest, **_kw):
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        bundle = _book_bundle(n_parts=2, toc_len=4)
        self._run(sdg_ctx, bundle)                    # 先填满缓存

        events: list = []
        sdg_ctx.progress = events.append
        self._run(sdg_ctx, bundle)                    # 第二次全部命中
        assert all(p.depth == 0 for p in events)

    def test_missing_part_falls_back(self, tmp_path, monkeypatch, sdg_ctx):
        def _fake(url, dest, **_kw):
            if "p=2" in url:
                raise _common.FetchError("限速失败")
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        bundle = _book_bundle(n_parts=2, toc_len=3)
        out = self._run(sdg_ctx, bundle, html_fallback=True)
        meta = json.loads((out.data / "meta.json").read_text(encoding="utf-8"))
        # 第二包（501-790章 → 这里只有 3 章，range 3-3）失败 → 第 3 章缺
        assert [m["p"] for m in meta["missing"]] == [2]
        assert meta["covered"] == [0, 1]

    def test_missing_part_aborts_without_fallback(self, tmp_path, monkeypatch,
                                                  sdg_ctx):
        def _fake(url, dest, **_kw):
            if "p=2" in url:
                raise _common.FetchError("限速失败")
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        bundle = _book_bundle(n_parts=2, toc_len=3)
        with pytest.raises(_common.FetchError):
            self._run(sdg_ctx, bundle, html_fallback=False)

    def test_failed_part_not_reused(self, tmp_path, monkeypatch, sdg_ctx):
        """失败的分包被截断为 0 字节 —— 下次不会被当成缓存复用。"""
        def _fail(url, dest, **_kw):
            if "p=2" in url:
                dest.write(b"half")          # 半截内容
                raise _common.FetchError("限速失败")
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fail)
        bundle = _book_bundle(n_parts=2, toc_len=3)
        self._run(sdg_ctx, bundle, html_fallback=True)
        cache = _cache_dir(tmp_path)
        assert (cache / "part-0001.txt").stat().st_size == 4096
        assert (cache / "part-0002.txt").stat().st_size == 0

        calls = []

        def _ok(url, dest, **_kw):
            calls.append(url)
            dest.write(b"y" * 16)
            return 16

        monkeypatch.setattr(_common, "stream_to_file", _ok)
        self._run(sdg_ctx, bundle, html_fallback=True)
        assert len(calls) == 1 and "p=2" in calls[0]

    def test_interrupt_truncates_partial(self, tmp_path, monkeypatch, sdg_ctx):
        """Ctrl-C 中断：半成品被截断为 0 字节（下次不会被当成缓存）。"""
        def _boom(url, dest, **_kw):
            dest.write(b"half")
            raise KeyboardInterrupt

        monkeypatch.setattr(_common, "stream_to_file", _boom)
        bundle = _book_bundle(n_parts=1, toc_len=3)
        with pytest.raises(KeyboardInterrupt):
            self._run(sdg_ctx, bundle)
        assert (_cache_dir(tmp_path) / "part-0001.txt").stat().st_size == 0

    def test_resume_reuses_cache(self, tmp_path, monkeypatch, sdg_ctx):
        """第二次 ``sources update``：已缓存的分包直接跳过，不再发起下载。"""
        calls = []

        def _fake(url, dest, **_kw):
            calls.append(url)
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        bundle = _book_bundle(n_parts=2, toc_len=3)
        self._run(sdg_ctx, bundle)
        assert len(calls) == 2
        calls.clear()
        self._run(sdg_ctx, bundle)            # 全部命中缓存
        assert calls == []

    def test_force_redownloads(self, tmp_path, monkeypatch, sdg_ctx):
        calls = []

        def _fake(url, dest, **_kw):
            calls.append(url)
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        bundle = _book_bundle(n_parts=2, toc_len=3)
        self._run(sdg_ctx, bundle)
        calls.clear()
        self._run(sdg_ctx, bundle, force=True)
        assert len(calls) == 2

    def test_handoff_keeps_cache(self, tmp_path, monkeypatch, sdg_ctx):
        """get-txt 返回的交接目录 ≠ 缓存区，缓存不被管线 dispose 误删。"""
        def _fake(url, dest, **_kw):
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        bundle = _book_bundle(n_parts=2, toc_len=3)
        out = self._run(sdg_ctx, bundle)
        handoff = out.data
        cache = _cache_dir(tmp_path)
        assert handoff != cache
        assert handoff.is_dir() and cache.is_dir()
        # 缓存分包齐全（断点续传靠它）
        assert (cache / "part-0001.txt").is_file()
        assert (cache / "part-0002.txt").is_file()
        assert (cache / "meta.json").is_file()
        # 交接目录同样可读（split-txt 消费它）
        assert (handoff / "part-0001.txt").is_file()
        assert (handoff / "meta.json").is_file()

    def test_no_token_fails_closed(self, tmp_path, monkeypatch):
        """无环境 / 无 token：拒绝写缓存（fail-closed），不退回 content/。"""
        def _fake(url, dest, **_kw):       # 不该被调用
            raise AssertionError("无 token 时不应发起下载")
        monkeypatch.setattr(_common, "stream_to_file", _fake)
        bundle = _book_bundle(n_parts=1, toc_len=3)
        with pytest.raises(RuntimeError, match="缓存不可写"):
            _txt.GET_TXT.run(bundle, _ctx(tmp_path))
        assert not (tmp_path / "content" / ".cache").exists()

    # ---- 缓存凭据：序号 p 不足以标识内容 ----

    def _counting(self, monkeypatch):
        calls: list[str] = []

        def _fake(url, dest, **_kw):
            calls.append(url)
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        return calls

    def test_repackaged_part_not_reused(self, tmp_path, monkeypatch, sdg_ctx):
        """站点重新分包：同 p 但 URL/标签/范围变化 → 不复用旧缓存。"""
        calls = self._counting(monkeypatch)
        self._run(sdg_ctx, _book_bundle(n_parts=1, toc_len=3))
        assert len(calls) == 1
        calls.clear()
        again = _book_bundle(n_parts=1, toc_len=3)
        again.data["parts"][0]["label"] = "测试书(1-3章)-重制.txt"
        self._run(sdg_ctx, again)
        assert len(calls) == 1, "分包定义已变化，缓存却仍被复用"

    def test_size_mismatch_not_reused(self, tmp_path, monkeypatch, sdg_ctx):
        """缓存文件大小与凭据记录不符（被截断 / 被改）→ 重下。"""
        calls = self._counting(monkeypatch)
        bundle = _book_bundle(n_parts=1, toc_len=3)
        self._run(sdg_ctx, bundle)
        assert len(calls) == 1
        calls.clear()
        (_cache_dir(tmp_path) / "part-0001.txt").write_bytes(b"short")
        self._run(sdg_ctx, bundle)
        assert len(calls) == 1, "大小不符却仍被当成缓存复用"

    def test_missing_meta_not_reused(self, tmp_path, monkeypatch, sdg_ctx):
        """没有 meta 凭据 → 旧缓存不直接复用（宁可重下）。"""
        calls = self._counting(monkeypatch)
        bundle = _book_bundle(n_parts=1, toc_len=3)
        self._run(sdg_ctx, bundle)
        assert len(calls) == 1
        calls.clear()
        (_cache_dir(tmp_path) / "meta.json").unlink()
        self._run(sdg_ctx, bundle)
        assert len(calls) == 1, "无凭据的缓存却被复用"

    def test_unchanged_definition_still_reused(self, tmp_path, monkeypatch,
                                             sdg_ctx):
        """定义未变 → 仍走断点续传（不因新校验而退化为全量重下）。"""
        calls = self._counting(monkeypatch)
        bundle = _book_bundle(n_parts=2, toc_len=3)
        self._run(sdg_ctx, bundle)
        assert len(calls) == 2
        calls.clear()
        self._run(sdg_ctx, bundle)
        assert calls == []
