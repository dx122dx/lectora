# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一 md 层：HTML 渲染器（图片策略 / 链接策略 / 新旧结构并存 / 白名单）。"""
from __future__ import annotations

from lectora.lib.markdown import (LibraryLinks, PassthroughLinks, null_link,
                          offline_image, parse, passthrough_image, render_html,
                          stream_image)


class _FakeVfs:
    """只实现 ``read(rel, load=False)`` 的替身（policy 是鸭子类型依赖）。"""

    def __init__(self, files: dict[str, bool]) -> None:
        self.files = files                      # rel → is_volume

    def read(self, rel, load=False):
        if rel not in self.files:
            return None
        return type("Ch", (), {"is_volume": self.files[rel], "meta": {}})()


class _NullStore:
    """``local`` 永远返回 None（模拟「未命中且不允许下载」）。"""

    def local(self, src, token="", *, allow_download=True):
        return None


class _HitStore:
    def local(self, src, token="", *, allow_download=True):
        return type("A", (), {"as_file_url": lambda self: "file:///tmp/x.png"})()


def _html(md: str, **kw) -> str:
    return render_html(parse(md), **kw)


# --------------------------------------------------------------------------- #
# 图片策略
# --------------------------------------------------------------------------- #

def test_image_stream_wraps_internal_only():
    out = _html("![a](get://assets/cache/x.png) ![b](https://x/i.png) ![c](data:image/png;base64,AA)",
                images=stream_image)
    assert "/api/internal?uri=get%3A%2F%2Fassets%2Fcache%2Fx.png" in out
    assert 'src="https://x/i.png"' in out
    assert 'src="data:image/png;base64,AA"' in out


def test_image_missing_keeps_legacy_placeholder():
    out = _html("![alt](get://assets/nope.png)",
                images=offline_image(_NullStore()))
    assert 'class="img-missing"' in out and "图片加载失败" in out


def test_image_offline_hit_and_miss():
    hit = _html("![a](get://assets/cache/x.png)", images=offline_image(_HitStore()))
    assert 'src="file:///tmp/x.png"' in hit and "img-missing" not in hit
    miss = _html("![a](get://assets/cache/x.png)",
                 images=offline_image(_NullStore()))
    assert "img-missing" in miss


def test_image_data_uri_untouched_offline():
    out = _html("![a](data:image/png;base64,AA)", images=offline_image(_NullStore()))
    assert 'src="data:image/png;base64,AA"' in out


def test_image_empty_src_dropped():
    out = _html("![](  )", images=passthrough_image)
    assert "<img" not in out


# --------------------------------------------------------------------------- #
# 图片结构：figure + figcaption（img-missing 类名保持不变）
# --------------------------------------------------------------------------- #

def test_image_wrapped_in_figure_with_caption():
    out = _html("![风景](x/1.png)\n", images=passthrough_image)
    assert ('<figure><img src="x/1.png" alt="风景">'
            '<figcaption>风景</figcaption></figure>') in out


def test_image_without_alt_has_no_caption():
    out = _html("![](x/1.png)\n", images=passthrough_image)
    assert "<figcaption>" not in out
    assert '<figure><img src="x/1.png"></figure>' in out


def test_missing_image_wrapped_in_figure():
    out = _html("![风景](x/nope.png)\n", images=offline_image(_NullStore()))
    assert '<figure><span class="img-missing"' in out
    assert out.rstrip().endswith("</figure>")


def test_image_only_paragraph_is_not_wrapped_in_p():
    """figure 是块级元素：独占一段的图片不该再包 <p>（会被解析器拆出空段）。"""
    out = _html("![风景](x/1.png)\n", images=passthrough_image)
    assert "<p>" not in out


def test_image_among_text_keeps_paragraph():
    out = _html("前 ![风景](x/1.png) 后\n", images=passthrough_image)
    assert out.startswith("<p>前 ")
    assert "<figcaption>风景</figcaption>" in out


# --------------------------------------------------------------------------- #
# 链接策略
# --------------------------------------------------------------------------- #

def test_links_anchor_and_external():
    vfs = _FakeVfs({})
    links = LibraryLinks(vfs, "a/b")
    out = _html("[锚](#x) [外](https://x/y)", links=links)
    assert '<a href="#x">锚</a>' in out
    assert 'href="https://x/y" target="_blank" rel="noopener"' in out


def test_links_vfs_hit_uses_frontend_protocol():
    links = LibraryLinks(_FakeVfs({"a/c": False, "d": True}), "a/b")
    out = _html("[章节](c) [目录](/d)", links=links)
    assert 'href="#" data-vfs-path="a/c" data-vfs-kind="md"' in out
    assert 'href="#" data-vfs-path="d" data-vfs-kind="dir"' in out


def test_links_wiki_fallback():
    links = LibraryLinks(_FakeVfs({}), "a/b",
                         wiki_base="https://wiki.example",
                         wiki_path="/wiki/书")
    out = _html("[条目](词条)", links=links)
    assert 'href="https://wiki.example/wiki/词条" target="_blank" rel="noopener"' in out


def test_links_without_wiki_config_left_alone():
    out = _html("[条目](词条)", links=LibraryLinks(_FakeVfs({}), "a/b"))
    assert 'href="词条"' in out


def test_links_passthrough_and_null():
    out = _html("[外](https://x/y) [内](词条)",
                links=PassthroughLinks())
    assert 'target="_blank" rel="noopener"' in out
    out2 = _html("[内](词条)", links=null_link)
    assert 'href="词条"' in out2 and "data-vfs-path" not in out2


# --------------------------------------------------------------------------- #
# 结构元素 / 原始 HTML 白名单
# --------------------------------------------------------------------------- #

def test_footnote_section_and_refs():
    out = _html("甲[^1]\n\n[^1]: 注文\n")
    assert '<sup class="fn-ref" id="fnref-1"><a href="#fn-1">[1]</a></sup>' in out
    assert '<section class="footnotes">' in out
    assert '<li id="fn-1" class="footnote">' in out
    assert 'class="fn-back"' in out


def test_task_list_checkbox():
    out = _html("- [ ] 待办\n- [x] 完成\n")
    assert out.count('class="task-list-item-checkbox"') == 2
    assert out.count("checked") == 1
    assert 'class="task-list-item"' in out


def test_code_fence_language_class():
    out = _html("```py\nprint(1)\n```\n")
    assert '<pre><code class="language-py">' in out


def test_table_structure():
    out = _html("| A | B |\n| --- | :--: |\n| a1 | b1 |\n")
    assert "<thead>" in out and "<tbody>" in out
    assert '<th style="text-align:center">B</th>' in out
    assert '<td style="text-align:center">b1</td>' in out


def test_raw_html_whitelist():
    out = _html("行内 <b>粗</b> 与 <script>alert(1)</script>")
    assert "<b>粗</b>" in out
    assert "&lt;script&gt;" in out and "<script>" not in out


def test_raw_html_block_escaped_when_not_whitelisted():
    out = _html("<div>块</div>\n")
    assert "&lt;div&gt;块&lt;/div&gt;" in out
    assert "<div>" not in out


def test_paragraph_html_escaped():
    out = _html("a < b & c\n")
    assert "a &lt; b &amp; c" in out


_ILLEGAL_IN_XML = [chr(c) for c in range(0x20) if c not in (9, 10, 13)] + ["\x7f"]


def test_control_chars_stripped_before_xml():
    """站点抓来的正文可能夹带 XML 非法控制字符。

    PDF / EPUB 的 HTML 会进 HTML / XML 解析器，带进去就是「All strings must
    be XML compatible」硬错误（与 docx 同一规则：``utils.text.xml_safe``）。
    解析器可能把某些控制字符折成 softbreak —— 断言的是「输出里不再有
    非法字符、文字没丢」，不是具体标签形态。
    """
    out = _html("坏\x02字\x0c好\x7f\n")
    assert not [c for c in _ILLEGAL_IN_XML if c in out]
    assert "坏字" in out and "好" in out


def test_control_chars_in_attributes_stripped():
    out = _html("![alt](http://x/y\x02.png)\n")
    assert "\x02" not in out
    assert "http://x/y.png" in out
