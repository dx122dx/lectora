# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""sudugu book：书目页与目录解析、取书。"""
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
# 书籍页 / 分包索引解析
# --------------------------------------------------------------------------- #

class TestParseBookPage:
    def test_fields(self):
        got = _book.parse_book_page(BOOK_PAGE)
        assert got["title"] == "测试书"
        assert got["author"] == "某某"
        assert got["words"] == "12.3万字"
        assert got["status"] == "已完结"
        assert got["category"] == "都市小说"
        assert got["intro"] == "简介第一段。\n\n简介第二段。"
        # 封面图（相对地址，原样保留；绝对化在 split-txt 的 build_index 做）
        assert got["cover"] == "/cover/51.jpg"
        # 最后更新：目录标题栏 <h2 id="dir"><span>更新时间：...</span>
        assert got["updated"] == "2026-09-03 06:31:42"

    def test_no_itemtxt(self):
        with pytest.raises(ValueError):
            _book.parse_book_page("<html><body>空的</body></html>")


class TestParseToc:
    def test_only_list_block(self):
        """顶部的「最新三章节」不在目录里 —— 不能混进来。"""
        got = _book.parse_toc(BOOK_PAGE)
        assert [x["title"] for x in got] == ["第一章", "第二章", "第三章"]
        assert [x["url"] for x in got] == ["/51/90.html", "/51/91.html",
                                           "/51/92.html"]

    def test_missing_block(self):
        with pytest.raises(ValueError):
            _book.parse_toc("<div>没有目录</div>")


# 目录分页夹具：首屏 2 章 + p-2.html 末页 1 章（共 3 章），结构贴合真实站点。
TOC_P1 = """
<html><body>
<div id="list" class="dir clear"><ul>
<li><a href="/51/90.html">第一章</a></li>
<li><a href="/51/91.html">第二章</a></li>
</ul></div>
<div class="pages bb"><span class="gl">上一页</span>
<a class="gr" href="p-2.html#dir">下一页</a></div>
</body></html>
"""
TOC_P2 = """
<html><body>
<div id="list" class="dir clear"><ul>
<li><a href="/51/92.html">第三章</a></li>
</ul></div>
<div class="pages bb"><span class="gl">上一页</span>
<span class="gr">下一页</span></div>
</body></html>
"""


class TestTocPagination:
    def test_extract_next(self):
        assert _book.extract_next_toc_page(TOC_P1) == "p-2.html"
        # 末页：下一页是禁用 span（无 href）→ 空串
        assert _book.extract_next_toc_page(TOC_P2) == ""

    def test_collect_follows_pages(self):
        def fake(url):
            return TOC_P2 if url.rstrip("/").endswith("p-2.html") else TOC_P1
        got = _book.collect_toc(
            TOC_P1, "https://www.sudugu/51/", fetch_page=fake)
        assert [x["title"] for x in got] == ["第一章", "第二章", "第三章"]
        assert [x["url"] for x in got] == ["/51/90.html", "/51/91.html",
                                           "/51/92.html"]

    def test_collect_single_page_no_nav(self):
        calls = []
        def fake(url):
            calls.append(url)
            return TOC_P2
        # 首屏没有分页导航 → 只取本页，绝不二次请求
        got = _book.collect_toc(
            BOOK_PAGE, "https://www.sudugu/51/", fetch_page=fake)
        assert [x["title"] for x in got] == ["第一章", "第二章", "第三章"]
        assert calls == []

    def test_collect_cycle_guard(self):
        """不存在的 p-N.html 被服务端回退成首屏内容时，不能无限循环。"""
        def fake(url):
            return TOC_P1  # 任何页都返回首屏
        got = _book.collect_toc(
            TOC_P1, "https://www.sudugu/51/", fetch_page=fake)
        assert [x["title"] for x in got] == ["第一章", "第二章"]



# get-book 分页集成夹具：首屏含 itemtxt + 2 章 + 下一页；p-2.html 末页 1 章。
GETBOOK_P1 = """
<html><body>
<div class="item"><div class="itemtxt">
<h1><i>12.3万字</i><a href="/51/#dir">测试书</a></h1>
<p><span>已完结</span><span>都市小说</span></p>
<p><a href="/zuozhe/?tag=某某">作者：某某</a></p>
</div></div>
<div class="des bb"><p>简介。</p></div>
<div id="list" class="dir clear"><ul>
<li><a href="/51/90.html">第一章</a></li>
<li><a href="/51/91.html">第二章</a></li>
</ul></div>
<div class="pages bb"><span class="gl">上一页</span>
<a class="gr" href="p-2.html#dir">下一页</a></div>
</body></html>
"""
GETBOOK_P2 = """
<html><body>
<div id="list" class="dir clear"><ul>
<li><a href="/51/92.html">第三章</a></li>
</ul></div>
<div class="pages bb"><span class="gl">上一页</span>
<span class="gr">下一页</span></div>
</body></html>
"""


class TestGetBook:
    def test_follows_toc_pagination(self, tmp_path, monkeypatch):
        base = _common.BASE_URL

        def _fake_fetch(url, **_kw):
            u = url.rstrip("/")
            if u == f"{base}/51":
                return GETBOOK_P1.encode("utf-8"), url
            if u == f"{base}/51/p-2.html":
                return GETBOOK_P2.encode("utf-8"), url
            if u == f"{base}/51/txt.html":
                return TXT_PAGE.encode("utf-8"), url
            raise _common.FetchError(f"未预期的 URL {url}")
        monkeypatch.setattr(_common, "fetch_page", _fake_fetch)
        monkeypatch.setattr(_book, "decode_bytes", lambda b: b.decode("utf-8"))
        ctx = _ctx(tmp_path, params={"book_id": "51"})
        out = _book.GET_BOOK.run(None, ctx)
        toc = out.data["toc"]
        assert [x["title"] for x in toc] == ["第一章", "第二章", "第三章"]
        assert out.meta["n_chapters"] == 3


class TestParseTxtParts:
    def test_parts(self):
        got = _book.parse_txt_parts(TXT_PAGE, "51")
        assert [x["p"] for x in got] == [1, 2]
        assert got[0]["url"] == "/txt/?id=51&p=1"
        assert got[0]["label"] == "测试书(1-500章).txt"

    def test_other_book_filtered(self):
        """列表全属于别的 id → 说明页面不是我们想要的，报错而不是返回空。"""
        with pytest.raises(ValueError):
            _book.parse_txt_parts(TXT_PAGE, "99")

    def test_no_parts(self):
        with pytest.raises(ValueError):
            _book.parse_txt_parts("<div id='list'>空的</div>")


class TestPartRange:
    @pytest.mark.parametrize("label, want", [
        ("测试书(1-500章).txt", (1, 500)),
        ("测试书(501-790章).txt", (501, 790)),
        ("测试书（1 - 500 章）.txt", (1, 500)),
        ("没有范围.txt", None),
        ("倒挂(5-1章).txt", None),
    ])
    def test_parse(self, label, want):
        assert _book.parse_part_range(label) == want


class TestResolveBookId:
    @pytest.mark.parametrize("raw, want", [
        ("51", "51"),
        (51, "51"),
        ("https://www.sudugu/51/", "51"),
        ("https://www.sudugu/51", "51"),
        ("/51/", "51"),
    ])
    def test_ok(self, raw, want):
        assert _book.resolve_book_id(raw) == want

    @pytest.mark.parametrize("raw", ["", None, "abc"])
    def test_bad(self, raw):
        with pytest.raises(ValueError):
            _book.resolve_book_id(raw)
