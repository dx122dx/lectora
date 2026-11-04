# -*- coding: utf-8 -*-
"""``sudugu`` 插件离线测试。

目录名含 ``.``，不是合法包名 —— 用 importlib 挂到合成包 ``sdgmods`` 下加载，
避免污染 ``sys.modules["modules"]``（真正的加载器会自己做隔离）。

全部用例**不联网**：网络层用 ``file://`` 或 monkeypatch 顶替。
"""
from __future__ import annotations

import importlib.util
import json
import logging
import sys
import time
import types
from pathlib import Path

import pytest

_PLUG_DIR = (Path(__file__).resolve().parent.parent
             / "plugins" / "sudugu")
_MOD_DIR = _PLUG_DIR / "modules"
_PKG = "sdgmods"

# 让 `plugins.sudugu.add_book` 这类绝对导入可达（repo 根未必在 sys.path）
_REPO_ROOT = _PLUG_DIR.parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _load(name: str):
    pkg = sys.modules.get(_PKG)
    if pkg is None:
        pkg = types.ModuleType(_PKG)
        pkg.__path__ = [str(_MOD_DIR)]
        sys.modules[_PKG] = pkg
    full = f"{_PKG}.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(
        full, _MOD_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


_common = _load("common")
_book = _load("book")
_txt = _load("txt")
_chapters = _load("chapters")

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

# --------------------------------------------------------------------------- #
# 夹具：结构与真实站点一致，内容是杜撰的
# --------------------------------------------------------------------------- #

BOOK_PAGE = """
<html><body>
<div class="item"><a href="/51/#dir"><img alt="测试书" src="/cover/51.jpg"/></a><div class="itemtxt">
<h1><i>12.3万字</i><a href="/51/#dir">测试书</a></h1>
<p><span>已完结</span><span>都市小说</span></p>
<p><a href="/zuozhe/?tag=某某">作者：某某</a></p>
<p><i>更新时间</i>最新三章节</p>
<ul><li><i>09-03</i><a href="/51/92.html">第三章</a></li></ul>
</div></div>
<h2 class="op bb"><a href="/51/90.html">开始阅读</a>
<a href="/51/txt.html#dir">TXT下载</a></h2>
<div class="des bb"><p>简介第一段。</p><p>简介第二段。</p></div>
<h2 id="dir"><span>更新时间：2026-09-03 06:31:42</span>
<a href="/51/#dir">全文目录</a></h2>
<div id="list" class="dir clear"><ul>
<li><a href="/51/90.html">第一章</a></li>
<li><a href="/51/91.html">第二章</a></li>
<li><a href="/51/92.html">第三章</a></li>
</ul></div>
</body></html>
"""

TXT_PAGE = """
<html><body>
<h2 id="dir"><span>更新时间</span><a href="javascript:void(0)">下载目录</a></h2>
<div id="list" class="dir clear"><ul>
<li><a href="/txt/?id=51&p=1">测试书(1-500章).txt</a></li>
<li><a href="/txt/?id=51&p=2">测试书(501-790章).txt</a></li>
</ul></div>
</body></html>
"""

CHAP_PAGE_1 = """
<html><body><div class="container">
<div class="submenu"><h1><a href="/51/">测试书</a> > 第三章</h1></div>
<div class="con">
<p>网页第一页第一段。</p><p>网页第一页第二段。</p>
</div>
<div class="prenext"><span><a href="/51/91.html">上一章</a></span>
<a href="/51/#dir">目录</a>
<span><a href="/51/92-2.html">下一页</a></span></div>
</div></body></html>
"""

CHAP_PAGE_2 = """
<html><body><div class="container">
<div class="con">
<p>网页第二页第一段。</p>
</div>
<div class="prenext"><span><a href="/51/92.html">上一页</a></span>
<a href="/51/#dir">目录</a>
<span><a href="/51/93.html">下一章</a></span></div>
</div></body></html>
"""

# 三页长章：page1→-2，page2→-3，page3→下一章
CHAP_PAGE_2B = """
<html><body><div class="container">
<div class="con">
<p>网页第二页第一段。</p>
</div>
<div class="prenext"><span><a href="/51/92.html">上一页</a></span>
<a href="/51/#dir">目录</a>
<span><a href="/51/92-3.html">下一页</a></span></div>
</div></body></html>
"""

CHAP_PAGE_3 = """
<html><body><div class="container">
<div class="con">
<p>网页第三页第一段。</p>
</div>
<div class="prenext"><span><a href="/51/92-2.html">上一页</a></span>
<a href="/51/#dir">目录</a>
<span><a href="/51/93.html">下一章</a></span></div>
</div></body></html>
"""


_CN_NUM = ["第一章", "第二章", "第三章", "第四章", "第五章"]


def _toc(n: int = 3) -> list[dict]:
    """书籍页目录的替身：标题用中文数字（与站点一致）。"""
    return [{"title": _CN_NUM[i - 1] if i <= len(_CN_NUM) else f"第{i}章",
             "url": f"/51/{89 + i}.html"} for i in range(1, n + 1)]


def _txt_bytes(titles: list[str], bodies: dict[str, str]) -> bytes:
    """拼一份与站点同格式的 TXT（UTF-8 + CRLF，封面块 + 全角缩进正文）。"""
    lines = ["《测试书》", "作者：某某", "来源：速读谷",
             "网址：http://www.sudugu", ""]
    for t in titles:
        if t not in bodies:
            continue
        lines.append(t)
        for para in str(bodies[t]).split("\n"):
            lines.append("　　" + para)
        lines.append("")
    return "\r\n".join(lines).encode("utf-8")


def _ctx(tmp_path, **kw) -> ModuleContext:
    ctx = ModuleContext(vfs=VFS(tmp_path / "content"),
                        http=default_http(), registry=make_registry(), params={},
                        log=logging.getLogger("test.sudugu"),
                        retry=RetryPolicy(max_times=1, delay=0.0))
    for k, v in kw.items():
        setattr(ctx, k, v)
    return ctx


def _book_bundle(*, book_id: str = "51", toc_len: int = 3,
                 n_parts: int = 1) -> Bundle:
    """构造一个最小 book bundle（data 为 dict），供 get-txt 测试。"""
    import math
    size = math.ceil(toc_len / max(1, n_parts))
    parts = []
    for k in range(n_parts):
        s = k * size + 1
        e = min((k + 1) * size, toc_len)
        if s > toc_len:
            break
        parts.append({"p": k + 1,
                      "label": f"x({s}-{e}章).txt",
                      "url": f"/txt/?id={book_id}&p={k + 1}"})
    return Bundle(data={
        "base_url": "https://www.sudugu",
        "book_id": book_id,
        "book_url": f"https://www.sudugu/{book_id}/",
        "title": "测试书", "author": "某某",
        "toc": _toc(toc_len),
        "parts": parts,
    }, meta={"kind": "sudugu:book"})


# 本源身份 / 授权：直接取 lectora 的唯一实现（避免测试复刻漂移）
_QUALIFIED = "sudugu:sudugu-51"
_SOURCE_PERMISSIONS = list(source_permissions("sudugu", "sudugu-51"))


@pytest.fixture
def sdg_ctx(tmp_path, app_env, root_token) -> ModuleContext:
    """本源执行上下文：Session 资源环境 + 每源 token（get-txt 的缓存读写靠它）。"""
    from lectora.components.security import TokenKind

    app_env(assets=tmp_path / "assets")
    tok = Session.current().security.derive(
        root_token, _SOURCE_PERMISSIONS, kind=TokenKind.EPHEMERAL,
        prefix=f"sources/{_QUALIFIED}", note="test:sudugu")
    return ModuleContext(
        vfs=VFS(tmp_path / "content"), http=default_http(), registry=make_registry(), params={},
        log=logging.getLogger("test.sudugu"),
        retry=RetryPolicy(max_times=1, delay=0.0),
        source_ns="sudugu", source_name="sudugu-51",
        access_token=tok,
        temp_dir=tmp_path,
    )


def _cache_dir(tmp_path) -> Path:
    """书籍缓存的物理位置（URI ``assets/modules/sudugu:get-txt/cache/51``，键为书籍 id）。"""
    return (Path(tmp_path) / "assets" / "local" / "modules"
            / "sudugu" / "get-txt" / "cache" / "51")


# --------------------------------------------------------------------------- #
# 清单 / io 链
# --------------------------------------------------------------------------- #

class TestPluginWiring:
    def test_manifest_parseable(self):
        from lectora.components.plugin.manifest import parse_manifest
        from lectora.components.plugin.root import PluginRoot
        m = parse_manifest(PluginRoot("sudugu", folder=_PLUG_DIR))
        assert m.id == "sudugu"
        assert m.api_version == 2
        assert sorted(d.id for d in m.declarations_of("module")) == [
            "fill-chapters", "get-book", "get-txt", "split-txt"]
        # 书目一律在本地动态层：插件目录不带静态数据源声明
        assert m.declarations_of("source") == []

    @pytest.mark.parametrize("key", ["get-book", "get-txt", "split-txt",
                                     "fill-chapters"])
    def test_module_ref_resolves(self, key):
        """``plugin.json`` 里的 ref 必须真能取到同名 Module。"""
        from lectora.components.plugin.manifest import parse_manifest
        from lectora.components.plugin.root import PluginRoot
        m = parse_manifest(PluginRoot("sudugu", folder=_PLUG_DIR))
        decl = next(d for d in m.declarations_of("module") if d.id == key)
        dotted, _, attr = decl.ref.partition(":")
        obj = getattr(PluginRoot("sudugu", folder=_PLUG_DIR)
                      .import_module(dotted), attr)
        assert isinstance(obj, Module)
        assert obj.manifest.id == key

    def test_io_chain(self):
        from lectora.components.module.pipeline import link_modules
        from lectora.components.module.registry import ModuleRegistry
        steps = [getattr(x, y) for x, y in (
            (_book, "GET_BOOK"), (_txt, "GET_TXT"),
            (_txt, "SPLIT_TXT"), (_chapters, "FILL_CHAPTERS"),
        )]
        steps.append(ModuleRegistry().get("update-library"))
        link_modules(steps)          # 不抛即通过

    def test_serial_only(self):
        """四个模块都声明串行 —— 并发抓取是最容易被判成爬虫的。"""
        for mod in (_book.GET_BOOK, _txt.GET_TXT, _txt.SPLIT_TXT,
                    _chapters.FILL_CHAPTERS):
            assert mod.manifest.parallel.exclusive is True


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


# --------------------------------------------------------------------------- #
# 加书脚本（框架内脚本：经插件加载口径取，不再按文件路径 exec）
# --------------------------------------------------------------------------- #

def _script_modules():
    """按**插件加载口径**取本插件的脚本模块（共享实现 + 两个入口）。

    顺带就是「跨顶层包共享模块对象」的现场验证：``scripts.books`` 里的
    ``from modules import book`` 拿到的必须与 ref 直取同一份（见 plugin/root.py）。
    """
    from lectora.components.plugin.root import PluginRoot

    root = PluginRoot("sudugu", folder=_PLUG_DIR)
    return root, root.import_module("scripts.books"), \
        root.import_module("scripts.add_book"), \
        root.import_module("scripts.clear_cache")


_ROOT, _books, _add_book, _clear_cache = _script_modules()


class _FakeAssets:
    """``ctx.reader.assets`` 的替身：记录调用并按 ``ok`` 决定成功 / 抛错。"""

    def __init__(self, owner: "_FakeCtx") -> None:
        self._owner = owner

    def delete(self, path, *, recursive: bool = False):
        owner = self._owner
        owner.sent.append(
            ("delete", path, {"recursive": "1"} if recursive else {}))
        if not owner._ok:
            raise FacadeError.from_response(Response.fail(
                str((owner._data or {}).get("code") or "internal"),
                str((owner._data or {}).get("message") or "")))
        return owner._data


class _FakeReader:
    """``ctx.reader`` 的替身（脚本只用到 assets 子域）。"""

    def __init__(self, owner: "_FakeCtx") -> None:
        self.assets = _FakeAssets(owner)


class _FakeLog:
    """``ctx.log`` 的替身：按级别收到什么就记什么（级别本身不参与断言）。"""

    def __init__(self, sink: list) -> None:
        self._sink = sink

    def debug(self, message: str) -> None:
        self._sink.append(message)

    def info(self, message: str) -> None:
        self._sink.append(message)

    def warning(self, message: str) -> None:
        self._sink.append(message)

    def error(self, message: str) -> None:
        self._sink.append(message)


class _FakeCtx:
    """脚本上下文替身：只记录 ``contribute`` / ``reader.assets``。

    默认 ``title_fetch=False``：这些用例不该联网（要书名就 monkeypatch
    ``books.fetch_title``）。
    """

    def __init__(self, *, ok: bool = True, data=None, settings=None) -> None:
        self.plugin = _books.NS
        self.settings = {"title_fetch": False, **(settings or {})}
        self.contrib: list = []
        self.sent: list = []
        self.logs: list = []
        self._ok = ok
        self._data = {"removed": 3} if data is None else data
        self.reader = _FakeReader(self)
        self.log = _FakeLog(self.logs)

    def contribute(self, kind, ident, data, *, description=""):
        self.contrib.append((kind, str(ident), dict(data)))
        return {"id": f"{self.plugin}:{ident}", "replaced": False}


class TestScriptRegistration:
    """脚本注册点整条链：声明 → 类别表展开 → PluginScript（两个脚本各管一件事）。"""

    @staticmethod
    def _expand(name: str):
        from lectora.components.plugin.contribution import KIND_SCRIPT
        from lectora.components.plugin.kinds import KIND_SPECS
        from lectora.components.plugin.manifest import parse_manifest
        from lectora.components.plugin.root import PluginRoot

        root = PluginRoot("sudugu", folder=_PLUG_DIR)
        decl = next(d for d in parse_manifest(root).declarations_of("script")
                    if d.id == name)
        (c,) = KIND_SPECS[KIND_SCRIPT].expand(decl, root, "sudugu")
        return decl, c

    def test_add_book_declared(self):
        decl, c = self._expand("add-book")
        assert decl.ref == "scripts.add_book:SCRIPT"
        assert c.ident.qualified == "sudugu:add-book"
        assert c.description and c.data.manifest.usage
        # 最小权限：只声明它真正用的那一条（写自己 ns 的动态层）
        assert c.data.manifest.resolve_uri_permissions("sudugu") == (
            "get://contribution/dynamic/new/source/sudugu/*",)

    def test_clear_cache_declared(self):
        decl, c = self._expand("clear-cache")
        assert decl.ref == "scripts.clear_cache:SCRIPT"
        assert c.ident.qualified == "sudugu:clear-cache"
        assert c.data.manifest.resolve_uri_permissions("sudugu") == (
            "delete://assets/modules/sudugu:get-txt/cache/**",)

    def test_permissions_do_not_overlap(self):
        """名字与功能严格对应：加书不能删缓存，清缓存也写不了条目。"""
        a = set(self._expand("add-book")[1].data.manifest.uri_permissions)
        b = set(self._expand("clear-cache")[1].data.manifest.uri_permissions)
        assert not a & b

    def test_human_names_present(self):
        """模块与脚本都补了人读名（展示层缺省回落 id，但别再依赖回落）。"""
        from lectora.components.module.registry import ModuleRegistry
        from lectora.components.plugin.kinds import KIND_SPECS
        from lectora.components.plugin.manifest import parse_manifest
        from lectora.components.plugin.root import PluginRoot

        registry = ModuleRegistry()
        assert [n for n in registry.list_builtin()
                if not registry.get(n).manifest.name] == []
        root = PluginRoot("sudugu", folder=_PLUG_DIR)
        m = parse_manifest(root)
        for kind in ("module", "script"):
            for decl in m.declarations_of(kind):
                (c,) = KIND_SPECS[kind].expand(decl, root, "sudugu")
                assert c.data.manifest.name, f"{kind} {decl.id} 缺人读名"

    def test_cross_top_package_shared(self):
        """``scripts.books`` 里的 ``modules.*`` 与 ref 直取是同一份。"""
        assert _books._book is _ROOT.import_module("modules.book")
        assert _books._common is _ROOT.import_module("modules.common")


class TestKnobs:
    """请求类旋钮走**插件配置**（``plugins config set`` / ``-cplugin:``），不堆 flag。"""

    def test_defaults(self):
        assert _books.knobs({}) == _books.DEFAULTS

    def test_override(self):
        got = _books.knobs({"min_interval": "2.5", "jitter": 1,
                            "title_fetch": "false", "html_fallback": False})
        assert got["min_interval"] == 2.5
        assert got["jitter"] == 1.0
        assert got["title_fetch"] is False
        assert got["html_fallback"] is False

    def test_string_false_is_false(self):
        """字符串 ``"false"`` 不能因为 ``bool("false")`` 而变 True。"""
        assert _books.knobs({"html_fallback": "false"})["html_fallback"] \
            is False

    def test_bad_value_falls_back(self, capsys):
        got = _books.knobs({"min_interval": "abc", "title_fetch": "maybe"})
        assert got["min_interval"] == 2.0
        assert got["title_fetch"] is True
        assert "无效" in capsys.readouterr().out


class TestAddBook:
    def test_build_source_offline(self):
        entry = _books.build_source("51", title=None)
        assert entry["id"] == "sudugu-51"      # 标识
        assert entry["name"] == "51"            # 人读名：没抓到书名 → 兜底 book_id
        assert entry["path"] == "Sudugu/51/"
        assert entry["parallel"] is False
        assert [s.get("module") if isinstance(s, dict) else s
                for s in entry["pipeline"]] == [
            "sudugu:get-book", "sudugu:get-txt",
            "sudugu:split-txt", "sudugu:fill-chapters",
            "builtin:update-library"]
        assert entry["pipeline"][0]["params"]["book_id"] == "51"

    def test_path_uses_book_id_not_title(self):
        """落库目录用 **book_id**：书名会变、还可能是保留名 / 超长串；
        id 稳定且天然安全（同一本书重加一次仍落在同一目录）。"""
        entry = _books.build_source("51", title="测试书/外传")
        assert entry["id"] == "sudugu-51"
        assert entry["name"] == "测试书/外传"    # 人读名 = 书名（原样，不清洗）
        assert entry["path"] == "Sudugu/51/"
        assert entry["description"] == "速读谷：测试书/外传"

    def test_force_flag(self):
        entry = _books.build_source("51", force=True)
        assert entry["pipeline"][1]["params"].get("force") is True

    def test_cache_rel(self):
        assert _books.cache_rel("51") == (
            "modules/sudugu:get-txt/cache/51")

    def test_run_contributes_source(self):
        """加书经 ``ctx.contribute``（= 贡献 URI），只读声明、不自己拼路径。"""
        ctx = _FakeCtx()
        assert _add_book.run(ctx, ["51"]) == 0
        assert ctx.sent == []                       # 加书不发 URI
        (kind, ident, data), = ctx.contrib
        assert (kind, ident) == ("source", "sudugu-51")
        assert data["path"] == "Sudugu/51/"
        assert [s.get("module") if isinstance(s, dict) else s
                for s in data["pipeline"]] == [
            "sudugu:get-book", "sudugu:get-txt",
            "sudugu:split-txt", "sudugu:fill-chapters",
            "builtin:update-library"]

    def test_run_positional_url(self):
        """位置参数收完整 URL（自动识别 book_id）。"""
        ctx = _FakeCtx()
        assert _add_book.run(ctx, ["https://www.suduguu.com/51/"]) == 0
        assert ctx.contrib[0][1] == "sudugu-51"

    def test_run_honours_name_and_path(self):
        ctx = _FakeCtx()
        _add_book.run(ctx, ["51", "--name", "other", "--path", "X/Y/"])
        (_, ident, data), = ctx.contrib
        assert ident == "other"
        assert data["path"] == "X/Y/"

    def test_run_requires_book(self):
        with pytest.raises(SystemExit) as e:
            _add_book.run(_FakeCtx(), [])
        assert int(e.value.code or 0) == 2

    def test_run_fetches_title_when_enabled(self, monkeypatch, capsys):
        """``title_fetch=true``（缺省）才联网取书名；``--dry-run`` 不落盘。"""
        monkeypatch.setattr(_books, "fetch_title", lambda *_a, **_k: "测试书")
        ctx = _FakeCtx(settings={"title_fetch": True})
        assert _add_book.run(ctx, ["51", "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert "速读谷：测试书" in out
        assert "Sudugu/51/" in out
        assert "contributions.json" in out
        assert ctx.contrib == []

    def test_run_reports_replaced(self, capsys):
        class _Replaced(_FakeCtx):
            def contribute(self, kind, ident, data, *, description=""):
                self.contrib.append((kind, str(ident), dict(data)))
                return {"id": f"{self.plugin}:{ident}", "replaced": True}

        assert _add_book.run(_Replaced(), ["51"]) == 0
        assert "覆盖" in capsys.readouterr().out

    # 书名清洗（_safe）随「path 改用 book_id」一起下线：目录名不再由书名生成
    # ——书名会变，还可能是 Windows 保留名 / 超长串。


class TestClearCache:
    """清缓存是**独立脚本**（名字与功能严格对应）。"""

    def test_uses_delete_uri(self):
        ctx = _FakeCtx()
        assert _clear_cache.run(ctx, ["51"]) == 0
        assert ctx.sent == [("delete",
                             "modules/sudugu:get-txt/cache/51",
                             {"recursive": "1"})]

    def test_accepts_url(self):
        ctx = _FakeCtx()
        _clear_cache.run(ctx, ["https://www.suduguu.com/51/"])
        assert ctx.sent[0][1].endswith("/cache/51")

    def test_requires_book(self):
        with pytest.raises(SystemExit):
            _clear_cache.run(_FakeCtx(), [])

    def test_missing_exits_1(self, capsys):
        """没东西可清 → 退出码 1（与旧脚本一致）。"""
        ctx = _FakeCtx(ok=False, data={"code": "not_found",
                                       "message": "文件不存在"})
        assert _clear_cache.run(ctx, ["51"]) == 1
        assert "没有可清空的缓存" in capsys.readouterr().out

    def test_error_goes_to_log(self):
        ctx = _FakeCtx(ok=False, data={"code": "malformed",
                                       "message": "需要 recursive"})
        assert _clear_cache.run(ctx, ["51"]) == 1
        assert any("清缓存失败" in m for m in ctx.logs)


# --------------------------------------------------------------------------- #
# 网络层（file:// 打底，不联网）
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# SiteResolver：域名候选 / 自愈 / 缓存
# --------------------------------------------------------------------------- #

class TestSiteResolver:
    def test_candidates_order(self, tmp_path, sdg_ctx, monkeypatch):
        """候选顺序：生效域名、配置、缓存、默认（去重保序）。"""
        monkeypatch.setattr(_common, "load_known_urls",
                            lambda ctx: ["https://cached.example"])
        monkeypatch.setattr(sdg_ctx, "settings",
                            {"base_url": "https://cfg.example/"})
        r = _common.SiteResolver(sdg_ctx)
        assert r.origins() == ["https://cfg.example",
                               "https://cached.example", _common.BASE_URL]
        r.adopt("https://start.example/")
        assert r.origins()[0] == "https://start.example"

    def test_final_origin_adopted_and_cached(self, tmp_path, monkeypatch,
                                             sdg_ctx):
        """终点 origin 与起点不同 → 纠正生效域名 + 记日志 + 写回网址缓存。"""
        logs: list[str] = []
        monkeypatch.setattr(sdg_ctx, "log", _FakeLog(logs))

        def _fake(url, **_kw):
            return b"<html/>", "https://new.example/51/"

        monkeypatch.setattr(_common, "fetch_page", _fake)
        r = _common.SiteResolver(sdg_ctx)
        r.page("/51/")
        assert r.base == "https://new.example"
        assert any("域名已纠正" in m for m in logs)
        assert _common.load_known_urls(sdg_ctx)[0] == "https://new.example"

    def test_same_origin_is_quiet(self, tmp_path, monkeypatch, sdg_ctx):
        """起点即终点（无需纠正）→ 不产生纠正日志。"""
        logs: list[str] = []
        monkeypatch.setattr(sdg_ctx, "log", _FakeLog(logs))

        def _fake(url, **_kw):
            return b"<html/>", url

        monkeypatch.setattr(_common, "fetch_page", _fake)
        r = _common.SiteResolver(sdg_ctx)
        r.page("/51/")
        assert r.base == _common.BASE_URL
        assert not any("纠正" in m for m in logs)

    def test_falls_back_to_next_candidate(self, tmp_path, monkeypatch,
                                          sdg_ctx):
        """首个候选致命失败 → 换下一个候选；命中的被记住。"""
        tried: list[str] = []

        def _fake(url, **_kw):
            tried.append(url)
            if "bad.example" in url:
                raise _common.FetchError("HTTP 404")
            return b"<html/>", url

        monkeypatch.setattr(_common, "fetch_page", _fake)
        r = _common.SiteResolver(sdg_ctx)
        r.adopt("https://bad.example")
        r.page("/51/")
        assert tried[0].startswith("https://bad.example")
        assert tried[1].startswith(_common.BASE_URL)
        assert r.base == _common.BASE_URL

    def test_all_candidates_fail_lists_tried(self, tmp_path, monkeypatch,
                                             sdg_ctx):
        def _boom(url, **_kw):
            raise _common.FetchError("HTTP 404")

        monkeypatch.setattr(_common, "fetch_page", _boom)
        r = _common.SiteResolver(sdg_ctx)
        with pytest.raises(_common.FetchError) as ei:
            r.page("/51/")
        assert "所有候选域名都失败" in str(ei.value)
        assert "/51/" in str(ei.value)

    def test_urls_cache_roundtrip(self, tmp_path, sdg_ctx):
        """plugin assets 的 urls 缓存：写后读回（去重、保序）。"""
        _common.save_known_urls(sdg_ctx, ["https://a.example",
                                          "https://b.example"])
        assert _common.load_known_urls(sdg_ctx) == ["https://a.example",
                                                    "https://b.example"]


class TestThrottle:
    def test_min_interval_respected(self):
        _common.reset_throttle()
        url = "https://www.sudugu/x"
        _common.throttle(url, min_interval=0.25, jitter=0.0)
        t0 = time.monotonic()
        _common.throttle(url, min_interval=0.25, jitter=0.0)
        assert (time.monotonic() - t0) >= 0.2
        _common.reset_throttle()

    def test_different_hosts_independent(self):
        _common.reset_throttle()
        _common.throttle("https://a.example/x", min_interval=0.3, jitter=0.0)
        t0 = time.monotonic()
        _common.throttle("https://b.example/x", min_interval=0.3, jitter=0.0)
        assert (time.monotonic() - t0) < 0.2
        _common.reset_throttle()


class TestStreamToFile:
    def test_stream_to_open_handle_truncates_first(self, tmp_path):
        """dest 是可写流（URI 句柄形态）：先清空再写，且不由 helper 关闭。"""
        src = tmp_path / "raw.bin"
        payload = b"abc" * 1000
        src.write_bytes(payload)
        dest = tmp_path / "out.bin"
        dest.write_bytes(b"stale" * 100)         # 旧内容更长
        with open(dest, "wb+") as fh:
            got = _common.stream_to_file(
                src.as_uri(), fh, policy=RetryPolicy(max_times=1, delay=0.0))
            assert not fh.closed                   # helper 不关闭调用方的流
        assert got == len(payload)
        assert dest.read_bytes() == payload

    def test_missing_source_raises_fetch_error(self, tmp_path):
        with pytest.raises(_common.FetchError):
            _common.fetch_bytes(
                (tmp_path / "nope.bin").as_uri(),
                policy=RetryPolicy(max_times=1, delay=0.0))


# --------------------------------------------------------------------------- #
# 经 run_steps（插件收窄视图）跑真实插件模块（回归）
# --------------------------------------------------------------------------- #

class TestRunStepsWithPluginModule:
    def test_get_txt_runs_under_plugin_view(self, tmp_path, monkeypatch,
                                          sdg_ctx):
        from lectora.components.module.policy import ParallelPolicy
        from lectora.components.module.module import Module, ModuleManifest
        from lectora.components.pipeline.steps import run_steps

        def _fake(url, dest, **_kw):
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        src = _txt.GET_TXT
        mod = Module(
            manifest=ModuleManifest(id=src.manifest.id,
                                    io=dict(src.manifest.io),
                                    namespace="sudugu",
                                    parallel=src.manifest.parallel),
            run=src.run)
        checks: dict = {}

        def _finish(bundle, ctx):
            # 下一步接手时上一步的临时目录会被回收，断言只能在这里做
            data = bundle.data
            checks["directory"] = isinstance(data, Path)
            checks["meta"] = (isinstance(data, Path)
                              and (data / "meta.json").is_file())
            return Bundle(meta={"kind": "builtin:done"})

        finish = Module(
            manifest=ModuleManifest(id="finish", io={},
                                    parallel=ParallelPolicy(mode="raw")),
            run=_finish)
        run_steps([(mod, {}), (finish, {})], sdg_ctx,
                  initial=_book_bundle(n_parts=1, toc_len=3))
        assert checks == {"directory": True, "meta": True}


