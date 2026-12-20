# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``lectora.components.resource.links`` 工具函数单元测试。"""
from __future__ import annotations

import pytest

from lectora.components.resource.links import Url, find_urls, is_headless, join_urls

# --------------------------------------------------------------------------- #
# is_headless
# --------------------------------------------------------------------------- #

class TestIsHeadless:
    def test_relative(self):
        assert is_headless("foo/bar.png") is True

    def test_dot_relative(self):
        assert is_headless("./foo.png") is True

    def test_absolute(self):
        assert is_headless("/foo/bar.png") is True

    def test_external_http(self):
        assert is_headless("http://x/y.png") is False

    def test_external_https(self):
        assert is_headless("https://x/y.png") is False

    def test_protocol_relative(self):
        assert is_headless("//cdn.x/y.png") is False

    def test_anchor(self):
        assert is_headless("#section") is False

    def test_data(self):
        assert is_headless("data:image/png;base64,AA") is False

    def test_mailto(self):
        assert is_headless("mailto:a@b") is False

    def test_already_assets(self):
        assert is_headless("get://assets/foo") is False

    def test_already_content(self):
        assert is_headless("get://content/x") is False

    def test_empty(self):
        assert is_headless("") is False

    def test_only_spaces(self):
        assert is_headless("   ") is False

    def test_does_not_reject_dotdot(self):
        # is_headless 不检查 .. —— 那是调用方的职责
        assert is_headless("../x.png") is True


# --------------------------------------------------------------------------- #
# find_urls
# --------------------------------------------------------------------------- #

class TestFindUrls:
    def test_single_image(self):
        urls = list(find_urls("![a](/x.png)"))
        assert len(urls) == 1
        u = urls[0]
        assert u.is_image is True
        assert u.text == "a"
        assert u.url == "/x.png"
        assert u.title == ""
        assert (u.start, u.end) == (0, 12)

    def test_single_link(self):
        urls = list(find_urls("[a](/x)"))
        assert len(urls) == 1
        u = urls[0]
        assert u.is_image is False
        assert u.text == "a"
        assert u.url == "/x"
        assert (u.start, u.end) == (0, 7)

    def test_double_quote_title(self):
        urls = list(find_urls('![a](/x.png "标题")'))
        assert urls[0].url == "/x.png"
        assert urls[0].title == ' "标题"'

    def test_single_quote_title(self):
        urls = list(find_urls("![a](/x.png '标题')"))
        assert urls[0].title == " '标题'"

    def test_multiple_mixed(self):
        text = "前 ![a](x.png) 中 [b](y.md) 后"
        urls = list(find_urls(text))
        assert [(u.is_image, u.url) for u in urls] == \
            [(True, "x.png"), (False, "y.md")]
        assert text[urls[0].start:urls[0].end] == "![a](x.png)"
        assert text[urls[1].start:urls[1].end] == "[b](y.md)"

    def test_empty_alt(self):
        urls = list(find_urls("![](x.png)"))
        assert urls[0].text == ""
        assert urls[0].url == "x.png"

    def test_no_links(self):
        assert list(find_urls("无链接")) == []

    def test_empty_text(self):
        assert list(find_urls("")) == []

    def test_text_with_space(self):
        urls = list(find_urls("[a b](x.md)"))
        assert urls[0].text == "a b"

    def test_returns_generator(self):
        import types
        assert isinstance(find_urls("x"), types.GeneratorType)


# --------------------------------------------------------------------------- #
# join_urls
# --------------------------------------------------------------------------- #

class TestJoinUrls:
    def test_empty(self):
        assert join_urls("abc", []) == "abc"

    def test_no_change(self):
        text = "前 ![a](/x.png) 后"
        urls = list(find_urls(text))
        assert join_urls(text, urls) == text

    def test_single_change(self):
        text = "A ![a](x.png) B"
        urls = list(find_urls(text))
        urls[0].url = "get://assets/new.png"
        assert join_urls(text, urls) == "A ![a](get://assets/new.png) B"

    def test_two_forward(self):
        text = "A ![a](x.png) B ![b](y.png) C"
        urls = list(find_urls(text))
        urls[0].url = "newx.png"
        urls[1].url = "newy.png"
        assert join_urls(text, urls) == \
            "A ![a](newx.png) B ![b](newy.png) C"

    def test_two_reverse_input(self):
        # 输入逆序结果一致
        text = "A ![a](x.png) B ![b](y.png) C"
        urls = list(find_urls(text))[::-1]
        urls[1].url = "newx.png"
        urls[0].url = "newy.png"
        assert join_urls(text, urls) == \
            "A ![a](newx.png) B ![b](newy.png) C"

    def test_title_preserved(self):
        text = '![a](/x.png "t")'
        urls = list(find_urls(text))
        urls[0].url = "y.png"
        assert join_urls(text, urls) == '![a](y.png "t")'

    def test_kind_preserved(self):
        text = "[a](/x)"
        urls = list(find_urls(text))
        urls[0].url = "y"
        assert join_urls(text, urls) == "[a](y)"

    def test_render_directly(self):
        u = Url(is_image=True, text="a", url="/x", title="", start=0, end=0)
        assert u.render() == "![a](/x)"
        u.url = "new"
        assert u.render() == "![a](new)"

    def test_context_around_links(self):
        text = "前缀![a](/x.png)中间![b](/y.png)后缀"
        urls = list(find_urls(text))
        urls[0].url = "X"
        urls[1].url = "Y"
        assert join_urls(text, urls) == "前缀![a](X)中间![b](Y)后缀"