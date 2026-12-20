# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""content / assets 子域：URI 映射（录音 registry）+ 真环境语义。

映射用假 registry 精确断言「方法 → URI + 参数」；语义（raw / nav / exists /
save_image）走真 Library 与真 token，避免只测字符串拼接。
"""
from __future__ import annotations

import io
from types import SimpleNamespace
from typing import Any

import pytest

from tests.support import make_config, make_library
from lectora.components.config import AppConfig
from lectora.facade import Facade, FacadeNotFound
from lectora.components.resource.uri import Response
from lectora.components.security import Token, TokenKind
from lectora.components.security.component import SecurityComponent
from lectora.components.resource.component import UriRegistryComponent


class _Recorder:
    """假 registry：记录 ``resolve`` 入参，按需返回预置 Response。"""

    def __init__(self, response: Response | None = None) -> None:
        self.calls: list[tuple[str, Any, dict]] = []
        self.response = response or Response(kind="value", data="ok")

    def resolve(self, uri: str, *, token: Any = None,
                **params: Any) -> Response:
        self.calls.append((uri, token, params))
        return self.response

    @property
    def last(self) -> tuple[str, Any, dict]:
        return self.calls[-1]


class _KeepBytes(io.BytesIO):
    """写句柄：Facade 会 ``close()``，这里保留内容供断言。"""

    def close(self) -> None:            # noqa: D102（刻意不关）
        pass


class _KeepText(io.StringIO):
    """文本写句柄：同上。"""

    def close(self) -> None:            # noqa: D102（刻意不关）
        pass


@pytest.fixture
def token() -> Token:
    return Token("app", "abc", TokenKind.RUNTIME)


@pytest.fixture
def rec() -> _Recorder:
    return _Recorder()


@pytest.fixture
def facade(token, rec) -> Facade:
    return Facade(token, registry=rec)


# --------------------------------------------------------------------------- #
# content：URI 映射
# --------------------------------------------------------------------------- #

class TestContentMapping:
    def test_read(self, facade, rec):
        facade.content.read("Halu/0001")
        assert rec.last == ("get://content/Halu/0001", facade.token, {})

    def test_read_strips_slashes(self, facade, rec):
        facade.content.read("/Halu/0001/")
        assert rec.last[0] == "get://content/Halu/0001"

    def test_read_raw(self, facade, rec):
        facade.content.read("Halu", raw=True)
        assert rec.last == ("get://content/Halu", facade.token, {"raw": "1"})

    def test_root(self, facade, rec):
        facade.content.root()
        assert rec.last[0] == "get://content/"

    def test_children(self, facade, rec):
        facade.content.children("Halu", offset=5, limit=10)
        assert rec.last == ("library://content/Halu", facade.token,
                            {"query": "children", "offset": 5, "limit": 10})

    def test_iter_children(self, facade, rec):
        facade.content.iter_children("Halu")
        assert rec.last[0] == "library://content/Halu"
        assert rec.last[2] == {"query": "children", "iter": "1",
                               "offset": 0, "limit": 0}

    def test_search(self, facade, rec):
        facade.content.search("关键词")
        assert rec.last == ("library://content/", facade.token,
                            {"query": "search", "q": "关键词",
                             "offset": 0, "limit": 100})

    def test_iter_search(self, facade, rec):
        facade.content.iter_search("kw", offset=2)
        assert rec.last[2] == {"query": "search", "iter": "1", "q": "kw",
                               "offset": 2, "limit": 0}

    def test_count_unwraps_counts(self, facade, rec):
        rec.response = Response(kind="value", data={"counts": {"Halu": 7}})
        assert facade.content.count("Halu") == 7
        assert rec.last[0] == "library://content/Halu"
        assert rec.last[2] == {"query": "count"}

    def test_count_missing_key_is_zero(self, facade, rec):
        rec.response = Response(kind="value", data={"counts": {}})
        assert facade.content.count("Nope") == 0

    def test_counts(self, facade, rec):
        rec.response = Response(kind="value", data={"counts": {"a": 1}})
        assert facade.content.counts(["a"]) == {"a": 1}
        assert [c[0] for c in rec.calls] == ["library://content/a"]

    def test_nav(self, facade, rec):
        rec.response = Response(kind="value", data={"index": 1, "total": 2})
        assert facade.content.nav("Halu/0001")["index"] == 1
        assert rec.last[2] == {"query": "nav"}

    def test_exists_swallows_not_found(self, facade, rec):
        rec.response = Response.fail("not_found", "没有")
        assert facade.content.exists("Nope") is False

    def test_exists_propagates_other_errors(self, facade, rec):
        from lectora.facade import FacadeUnauthorized

        rec.response = Response.fail("unauthorized", "无权")
        with pytest.raises(FacadeUnauthorized):
            facade.content.exists("x")


# --------------------------------------------------------------------------- #
# assets：URI 映射
# --------------------------------------------------------------------------- #

class TestAssetsMapping:
    def test_get(self, facade, rec):
        facade.assets.get("cache/a.png")
        assert rec.last[:-1] == ("get://assets/cache/a.png", facade.token)

    def test_read(self, facade, rec):
        facade.assets.read("local/a.md", encoding="gbk")
        assert rec.last[0] == "read://assets/local/a.md"
        assert rec.last[2] == {"encoding": "gbk"}

    def test_open_write_mode(self, facade, rec):
        facade.assets.open("cache/x", mode="wb")
        assert rec.last == ("open://assets/cache/x", facade.token, {"mode": "wb"})

    def test_open_optional_params_omitted(self, facade, rec):
        facade.assets.open("cache/x")
        assert rec.last[2] == {"mode": "rb"}

    def test_json(self, facade, rec):
        facade.assets.json("sources/ns:book/constants.json")
        assert rec.last[0] == "json://assets/sources/ns:book/constants.json"

    def test_field(self, facade, rec):
        facade.assets.field("sources/ns:book/constants.json", "a.b")
        assert rec.last[0] == "get://assets/sources/ns:book/constants.json$a.b"

    def test_urls(self, facade, rec):
        facade.assets.urls("sources/ns:book/@bases", rel="1/x.png")
        assert rec.last[0] == "url-bases://assets/sources/ns:book/@bases"
        assert rec.last[2] == {"path": "1/x.png"}

    def test_urls_without_rel(self, facade, rec):
        facade.assets.urls("sources/ns:book/@bases")
        assert rec.last[2] == {}

    def test_delete(self, facade, rec):
        facade.assets.delete("modules/ns:m/cache", recursive=True)
        assert rec.last[0] == "delete://assets/modules/ns:m/cache"
        assert rec.last[2] == {"recursive": "1"}

    def test_delete_file(self, facade, rec):
        facade.assets.delete("cache/a.png")
        assert rec.last[2] == {}

    def test_exists_true_closes_handle(self, facade, rec):
        handle = io.BytesIO(b"x")
        rec.response = Response(kind="open", data=handle)
        assert facade.assets.exists("cache/a.png") is True
        assert handle.closed

    def test_exists_false(self, facade, rec):
        rec.response = Response.fail("not_found", "没有")
        assert facade.assets.exists("cache/none.png") is False


class TestAssetsWriters:
    def test_write_text_uses_open_w(self, facade, rec):
        buf = _KeepText()
        rec.response = Response(kind="open", data=buf)
        facade.assets.write_text("sources/ns:b/a.txt", "内容")
        assert rec.calls[0][0] == "open://assets/sources/ns:b/a.txt"
        assert rec.calls[0][2] == {"mode": "w", "encoding": "utf-8"}
        assert buf.getvalue() == "内容"

    def test_write_bytes(self, facade, rec):
        buf = _KeepBytes()
        rec.response = Response(kind="open", data=buf)
        facade.assets.write_bytes("cache/a.bin", b"\x01\x02")
        assert rec.last[2] == {"mode": "wb"}
        assert buf.getvalue() == b"\x01\x02"

    def test_save_image_names_and_writes(self, facade, rec):
        buf = _KeepBytes()
        rec.response = Response(kind="open", data=buf)
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        name = facade.assets.save_image(png, "cache-key")
        assert name is not None and name.endswith(".png")
        assert rec.last[0] == f"open://assets/cache/{name}"
        assert rec.last[2] == {"mode": "wb"}
        assert buf.getvalue() == png

    def test_save_image_rejects_non_image(self, facade, rec):
        assert facade.assets.save_image(b"not-an-image", "k") is None
        assert rec.calls == []


# --------------------------------------------------------------------------- #
# 真环境：raw / nav / exists（LibraryRunner + content origin）
# --------------------------------------------------------------------------- #

@pytest.fixture
def content_root(tmp_path) -> Any:
    c = tmp_path / "content"
    (c).mkdir(parents=True, exist_ok=True)
    (c / "_index.md").write_text(
        "---\ntitle: 根\ntype: volume\n---\n", encoding="utf-8")
    halu = c / "Halu"
    halu.mkdir(parents=True)
    (halu / "_index.md").write_text(
        "---\ntitle: Halu\ntype: volume\n---\n", encoding="utf-8")
    v1 = halu / "0001"
    v1.mkdir()
    (v1 / "_index.md").write_text(
        "---\ntitle: 第一卷\ntype: volume\n---\n", encoding="utf-8")
    (v1 / "0001.md").write_text(
        "---\ntitle: 第一章\nauthor: 张三\n---\n正文一\n", encoding="utf-8")
    (v1 / "0002.md").write_text(
        "---\ntitle: 第二章\n---\n正文二\n", encoding="utf-8")
    return c


@pytest.fixture
def real(tmp_path, app_env, root_token, session, content_root):
    from lectora.components.content.library import Library

    app_env(lib=make_library(make_config(root=tmp_path)), content=content_root)
    tok = session.get[SecurityComponent]().derive(
        root_token, ["get://content/**", "library://content/**"],
        note="test-facade-content")
    return SimpleNamespace(facade=Facade(tok, registry=session.get[UriRegistryComponent]()),
                           root=content_root)


class TestContentReal:
    def test_read_renders(self, real):
        ch = real.facade.content.read("Halu/0001/0001")
        assert ch["title"] == "第一章"
        assert ch["body"].strip() == "正文一"
        assert ch["is_dir"] is False
        assert "html" in ch and "text" in ch

    def test_read_raw_skips_render(self, real):
        ch = real.facade.content.read("Halu/0001/0001", raw=True)
        assert ch["title"] == "第一章"
        assert ch["body"].strip() == "正文一"
        assert ch["meta"]["author"] == "张三"
        assert ch["chain"]
        assert "html" not in ch and "text" not in ch

    def test_read_missing(self, real):
        with pytest.raises(FacadeNotFound):
            real.facade.content.read("Nope")

    def test_exists(self, real):
        assert real.facade.content.exists("Halu/0001/0001") is True
        assert real.facade.content.exists("Halu/9999") is False

    def test_children(self, real):
        view = real.facade.content.children("Halu/0001")
        assert [x["name"] for x in view["children"]] == ["0001", "0002"]
        assert view["total"] == 2

    def test_iter_children_is_lazy(self, real):
        stream = real.facade.content.iter_children("Halu/0001")
        assert stream.total == 2
        assert [x["name"] for x in stream.items] == ["0001", "0002"]

    def test_count(self, real):
        assert real.facade.content.count("Halu") == 2

    def test_nav(self, real):
        nav = real.facade.content.nav("Halu/0001/0001")
        assert nav["prev"] is None
        assert nav["next"] == "Halu/0001/0002"

    def test_search(self, real):
        got = real.facade.content.search("第一章")
        assert [x["title"] for x in got["items"]] == ["第一章"]
