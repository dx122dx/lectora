# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``Library`` 单元测试：目录视图 / 搜索 / 导航 / collect。

不依赖网络、不依赖 webview——用 tmp content/ 直接构造。
"""
from __future__ import annotations

from datetime import datetime

import pytest

from tests.support import make_config, make_library
from lectora.components.content.library import TreeNode
from lectora.components.config import AppConfig
from lectora.typecheck import is_shape
from lectora.core.session import Session
from lectora.components.security.component import SecurityComponent
from lectora.components.resource.component import UriRegistryComponent


@pytest.fixture
def content_root(tmp_path):
    """最小 content/ 结构：

        content/
          _index.md           （title=根）
          Halu/
            _index.md         （title=Halu）
            0001/
              _index.md       （title=第一卷）
              0001.md         （title=第一章, author=张三）
              0002.md         （title=第二章）
            0002/
              _index.md       （title=第二卷）
              0001.md         （title=第三章）
    """
    c = tmp_path / "content"
    c.mkdir()

    (c / "_index.md").write_text(
        "---\ntitle: 根\ntype: volume\n---\n", encoding="utf-8")

    halu = c / "Halu"
    halu.mkdir()
    (halu / "_index.md").write_text(
        "---\ntitle: Halu\ntype: volume\n---\n", encoding="utf-8")

    v1 = halu / "0001"
    v1.mkdir()
    (v1 / "_index.md").write_text(
        "---\ntitle: 第一卷\ntype: volume\n---\n", encoding="utf-8")
    (v1 / "0001.md").write_text(
        "---\ntitle: 第一章\nauthor: 张三\n---\n正文一\n",
        encoding="utf-8")
    (v1 / "0002.md").write_text(
        "---\ntitle: 第二章\n---\n正文二\n", encoding="utf-8")

    v2 = halu / "0002"
    v2.mkdir()
    (v2 / "_index.md").write_text(
        "---\ntitle: 第二卷\ntype: volume\n---\n", encoding="utf-8")
    (v2 / "0001.md").write_text(
        "---\ntitle: 第三章\n---\n正文三\n", encoding="utf-8")

    return c


@pytest.fixture
def lib(tmp_path, content_root):
    config = make_config(root=tmp_path)
    return make_library(config)


class TestDirWithoutIndex:
    """中间目录自身没有 ``_index.md`` 时仍可浏览（网页 404 的回归点）。

    网页链路是 ``/api/chapter`` → ``Library.get_md`` → ``VFS.read``；无索引的
    目录若返回 ``None`` 就会变成「章节不存在」。速读谷的 ``Sudugu/``（只放书、
    自身无索引）正是这种形态。
    """

    @staticmethod
    def _bare_dir(content_root, rel: str = "Sudugu") -> str:
        book = content_root / rel / "某书"
        book.mkdir(parents=True)
        (book / "_index.md").write_text(
            "---\ntitle: 某书\ntype: volume\n---\n", encoding="utf-8")
        (book / "0001.md").write_text(
            "---\ntitle: 第一章\n---\n正文\n", encoding="utf-8")
        assert not (content_root / rel / "_index.md").exists()
        return rel

    def test_get_md_returns_browsable_volume(self, tmp_path, content_root):
        rel = self._bare_dir(content_root)
        c = make_library(make_config(root=tmp_path)).get_md(rel)
        assert c is not None
        assert c["is_dir"] is True
        assert c["title"] == "Sudugu"
        assert c["body"] == ""
        assert c["chain"]                      # 目录链算得出来（不炸）

    def test_children_of_indexless_dir(self, tmp_path, content_root):
        rel = self._bare_dir(content_root)
        lib = make_library(make_config(root=tmp_path))
        got = lib.children(rel)
        assert [x["name"] for x in got["children"]] == ["某书"]

    def test_nav_does_not_break(self, tmp_path, content_root):
        """``/api/chapter`` 对目录也调 ``nav()``：不能抛也不能错位。"""
        rel = self._bare_dir(content_root)
        nav = make_library(make_config(root=tmp_path)).nav(rel)
        assert (nav["prev"], nav["next"]) == (None, None)

    def test_render_html_is_empty_body(self, tmp_path, content_root):
        rel = self._bare_dir(content_root)
        c = make_library(make_config(root=tmp_path)).get_md(rel)
        assert c is not None and c["html"] == ""


class TestRootNode:
    def test_title(self, lib):
        assert lib.root_node()["title"] == "根"

    def test_kind(self, lib):
        assert lib.root_node()["kind"] == "dir"


class TestChildren:
    def test_root_has_one_dir(self, lib):
        r = lib.children("")
        assert r["total"] == 1
        assert r["children"][0]["kind"] == "dir"
        assert r["children"][0]["name"] == "Halu"

    def test_volume_title(self, lib):
        r = lib.children("Halu")
        assert r["total"] == 2
        titles = [c["title"] for c in r["children"]]
        assert titles == ["第一卷", "第二卷"]

    def test_chapters(self, lib):
        r = lib.children("Halu/0001")
        assert r["total"] == 2
        assert [c["name"] for c in r["children"]] == ["0001", "0002"]

    def test_missing_dir(self, lib):
        r = lib.children("no/such/path")
        assert r["total"] == 0
        assert r["children"] == []


class TestIterChildren:
    """惰性流：total 廉价计数 + 逐条产出（与 ``children`` 同构）。"""

    def test_total_and_items(self, lib):
        stream = lib.iter_children("Halu")
        assert stream.total == 2
        assert [c["name"] for c in stream.items] == ["0001", "0002"]

    def test_matches_children(self, lib):
        assert list(lib.iter_children("Halu").items) == \
            lib.children("Halu")["children"]

    def test_offset_resume(self, lib):
        stream = lib.iter_children("Halu", offset=1, limit=1)
        assert stream.total == 2                 # total 仍是全量
        assert [c["name"] for c in stream.items] == ["0002"]

    def test_missing_dir(self, lib):
        stream = lib.iter_children("no/such/path")
        assert stream.total == 0
        assert list(stream.items) == []

    def test_items_are_lazy(self, lib):
        assert not isinstance(lib.iter_children("Halu").items, list)


class TestNodeMetaProjection:
    """节点 meta 投影：展示字段 + ``extra`` 原样透传。

    front matter 的 ``date`` 经 YAML 解析后是 ``datetime``、``author`` 可能是
    整数；旧式顶层的 volume/chapter/zid/aid 不再投影（内容迁移后由 ``extra``
    携带）。投影结果必须始终满足 ``TreeNode`` 契约。
    """

    @staticmethod
    def _write(content_root, name: str, fm: str) -> str:
        (content_root / "Halu" / "0001" / f"{name}.md").write_text(
            f"---\n{fm}\n---\n正文\n", encoding="utf-8")
        return "Halu/0001"

    @staticmethod
    def _node(lib, rel: str, name: str) -> dict:
        return next(x for x in lib.children(rel)["children"]
                    if x["name"] == name)

    def test_date_keeps_native_type(self, tmp_path, content_root):
        rel = self._write(content_root, "0003",
                          "title: 数字字段\nauthor: 123\n"
                          "date: 2011-09-09 20:09:38")
        meta = self._node(make_library(make_config(root=tmp_path)), rel, "0003")["meta"]
        assert meta["author"] == "123"
        assert meta["date"] == datetime(2011, 9, 9, 20, 9, 38)

    def test_legacy_top_level_keys_not_projected(self, tmp_path, content_root):
        rel = self._write(content_root, "0003",
                          "title: 旧布局\nvolume: '0001'\nchapter: '0003'\n"
                          "zid: 2285\naid: 9025")
        meta = self._node(make_library(make_config(root=tmp_path)), rel, "0003")["meta"]
        assert set(meta) == {"author", "tags", "extra"}
        assert "date" not in meta
        assert meta["extra"] == {}

    def test_extra_passthrough(self, tmp_path, content_root):
        rel = self._write(content_root, "0003",
                          "title: 新布局\nextra:\n  zid: 2285\n  aid: 9025")
        meta = self._node(make_library(make_config(root=tmp_path)), rel, "0003")["meta"]
        assert meta["extra"] == {"zid": 2285, "aid": 9025}

    def test_shape_matches_contract(self, tmp_path, content_root):
        rel = self._write(content_root, "0003",
                          "title: 契约\nauthor: 张三\n"
                          "date: 2011-09-09 20:09:38\nextra:\n  zid: 1")
        lib = make_library(make_config(root=tmp_path))
        for item in (lib.children("Halu")["children"]
                     + lib.children(rel)["children"]):
            assert is_shape(item, TreeNode)


class TestDirChain:
    def test_root(self, lib):
        chain = lib.dir_chain("")
        assert len(chain) == 1
        assert chain[0]["name"] == ""
        assert chain[0]["title"] == "根"

    def test_nested(self, lib):
        chain = lib.dir_chain("Halu/0001/0001")
        names = [c["name"] for c in chain]
        assert names == ["", "Halu", "0001", "0001"]
        assert chain[1]["title"] == "Halu"
        assert chain[2]["title"] == "第一卷"
        assert chain[3]["title"] == "第一章"

    def test_last_is_chapter(self, lib):
        chain = lib.dir_chain("Halu/0001/0001")
        assert chain[-1]["is_volume"] is False

    def test_last_is_volume(self, lib):
        chain = lib.dir_chain("Halu/0001")
        assert chain[-1]["is_volume"] is True


class TestGetMd:
    def test_basic(self, lib):
        c = lib.get_md("Halu/0001/0001")
        assert c is not None
        assert c["title"] == "第一章"
        assert c["meta"]["author"] == "张三"
        assert "正文一" in c["body"]

    def test_html_stream(self, lib):
        c = lib.get_md("Halu/0001/0001")
        assert "html" in c
        assert "<p>正文一</p>" in c["html"]

    def test_missing(self, lib):
        assert lib.get_md("no/such") is None

    def test_volume(self, lib):
        c = lib.get_md("Halu/0001")
        assert c["is_dir"] is True
        assert c["title"] == "第一卷"

    def test_cache(self, lib):
        c1 = lib.get_md("Halu/0001/0001")
        c2 = lib.get_md("Halu/0001/0001")
        assert c1 is c2


# --------------------------------------------------------------------------- #
# 章节 HTML / text：渲染期产出（不再对渲染后的 HTML 做正则后处理）
# --------------------------------------------------------------------------- #

_LINK_BODY = (
    "[锚](#x) [外](https://example.com/y)\n\n"
    "[内](0002) [卷](../0001) [未命中](词条)\n\n"
    "![图](get://assets/cache/x.png)\n"
)


def _write_chapter(root, rel: str, text: str) -> None:
    p = root / (rel + ".md")
    p.write_text(text, encoding="utf-8")


@pytest.fixture
def link_lib(tmp_path, content_root):
    """追加一章：正文含四类链接 + 一张内部图片（front matter 配了 wiki_path）。"""
    _write_chapter(content_root, "Halu/0001/0003",
                   "---\ntitle: 第三章\nwiki_path: /wiki/书\n---\n" + _LINK_BODY)
    return make_library(make_config(root=tmp_path))


def _chapter_html(lib, rel: str) -> str:
    """取 ``get_md`` 的 html 字段（本组用例只关心渲染产物）。"""
    c = lib.get_md(rel)
    assert c is not None, rel
    return str(c["html"])


class TestGetMdHtml:
    """``html`` 字段的四条链接分支与图片包装（前端协议逐条锁死）。"""

    def test_anchor_and_external(self, link_lib):
        html = link_lib.get_md("Halu/0001/0003")["html"]
        assert '<a href="#x">锚</a>' in html
        assert ('href="https://example.com/y" target="_blank" rel="noopener"'
                in html)

    def test_internal_hits_use_frontend_protocol(self, link_lib):
        html = link_lib.get_md("Halu/0001/0003")["html"]
        # 相对链接命中章节 → md；``..`` 归一化后命中卷目录 → dir
        assert ('href="#" data-vfs-path="Halu/0001/0002" '
                'data-vfs-kind="md"') in html
        assert 'href="#" data-vfs-path="Halu/0001" data-vfs-kind="dir"' in html

    def test_unresolved_without_wiki_base_left_alone(self, tmp_path,
                                                     content_root):
        # 只有 wiki_path 没有 wiki_base：不改写（base 只来自章节元数据）
        _write_chapter(content_root, "Halu/0001/0003",
                       "---\ntitle: 第三章\nwiki_path: /wiki/书\n---\n"
                       "[未命中](词条)\n")
        lib = make_library(make_config(root=tmp_path))
        html = _chapter_html(lib, "Halu/0001/0003")
        assert 'href="词条"' in html
        assert "wiki/词条" not in html

    def test_front_matter_wiki_base_used(self, tmp_path, content_root):
        _write_chapter(content_root, "Halu/0001/0003",
                       "---\ntitle: 第三章\nwiki_base: https://wiki.example\n"
                       "wiki_path: /w/书\n---\n[未命中](词条)\n")
        lib = make_library(make_config(root=tmp_path))
        html = _chapter_html(lib, "Halu/0001/0003")
        assert 'href="https://wiki.example/w/词条"' in html

    def test_unresolved_without_wiki_path_left_alone(self, tmp_path,
                                                     content_root):
        _write_chapter(content_root, "Halu/0001/0003",
                       "---\ntitle: 第三章\n---\n[未命中](词条)\n")
        lib = make_library(make_config(root=tmp_path))
        html = _chapter_html(lib, "Halu/0001/0003")
        assert 'href="词条"' in html
        assert "data-vfs-path" not in html

    def test_image_wrapped_in_figure(self, link_lib):
        html = link_lib.get_md("Halu/0001/0003")["html"]
        assert '<figure><img src="/api/internal?uri=' in html
        assert "<figcaption>图</figcaption></figure>" in html


class TestGetMdText:
    """``text`` 与 ``html`` 同源（同一棵节点树），保留文本结构。"""

    def test_plain_chapter(self, lib):
        assert lib.get_md("Halu/0001/0001")["text"].strip() == "正文一"

    def test_links_keep_text_only(self, link_lib):
        text = link_lib.get_md("Halu/0001/0003")["text"]
        assert "锚" in text and "https://example.com/y" not in text
        assert "[图片：图]" in text
        # 站内链接退化为文字，不泄漏 data-vfs 属性
        assert "data-vfs" not in text


class TestSearch:
    def test_hit(self, lib):
        r = lib.search("章")
        assert r["total"] == 3

    def test_path_hit(self, lib):
        r = lib.search("halu/0001/0002")
        assert r["total"] >= 1

    def test_empty_query(self, lib):
        assert lib.search("")["total"] == 0

    def test_no_match(self, lib):
        assert lib.search("不存在")["total"] == 0

    def test_tags_included(self, lib):
        r = lib.search("章")
        for item in r["items"]:
            assert "tags" in item["meta"]


class TestIterSearch:
    """搜索流：``total`` 边扫边出时未知，走完后 ``count`` 即命中总数。"""

    def test_hits(self, lib):
        stream = lib.iter_search("章")
        assert stream.total is None
        assert list(stream.items) == lib.search("章")["items"]
        assert stream.count == 3

    def test_empty_query(self, lib):
        stream = lib.iter_search("")
        assert stream.total == 0
        assert list(stream.items) == []

    def test_paging(self, lib):
        stream = lib.iter_search("章", offset=1, limit=1)
        assert [x["title"] for x in stream.items] == \
            [x["title"] for x in lib.search("章", offset=1, limit=1)["items"]]
        assert stream.count == 3          # 被 limit 截断也报得出命中总数


class TestTitleIndexCache:
    """标题索引落盘：二次启动不重读 front matter，改过的文件才重读。"""

    def test_second_instance_reuses_cache(self, tmp_path, content_root,
                                          monkeypatch):
        from lectora.components.content.vfs import VFS

        assert make_library(make_config(root=tmp_path)).search("章")["total"] == 3
        assert (tmp_path / "assets" / "cache"
                / "content-index.json").exists()

        reads: list[str] = []
        real = VFS.read_meta
        monkeypatch.setattr(
            VFS, "read_meta",
            lambda self, rel: (reads.append(rel), real(self, rel))[1])

        assert make_library(make_config(root=tmp_path)).search("章")["total"] == 3
        assert reads == []                      # 全部命中缓存，一次没读

    def test_changed_file_is_reread(self, tmp_path, content_root, monkeypatch):
        from lectora.components.content.vfs import VFS

        assert make_library(make_config(root=tmp_path)).search("章")["total"] == 3
        (content_root / "Halu" / "0001" / "0002.md").write_text(
            "---\ntitle: 新章\n---\n正文\n", encoding="utf-8")

        reads: list[str] = []
        real = VFS.read_meta
        monkeypatch.setattr(
            VFS, "read_meta",
            lambda self, rel: (reads.append(rel), real(self, rel))[1])

        lib = make_library(make_config(root=tmp_path))
        assert lib.search("新章")["total"] == 1
        assert reads == ["Halu/0001/0002"]      # 只重读变了的那一章


class TestNav:
    def test_middle(self, lib):
        n = lib.nav("Halu/0001/0001")
        assert n["index"] == 1
        assert n["total"] == 2
        assert n["prev"] is None
        assert n["next"] == "Halu/0001/0002"

    def test_last(self, lib):
        n = lib.nav("Halu/0001/0002")
        assert n["index"] == 2
        assert n["prev"] == "Halu/0001/0001"
        assert n["next"] is None

    def test_single(self, lib):
        n = lib.nav("Halu/0002/0001")
        assert n["index"] == 1
        assert n["total"] == 1
        assert n["prev"] is None
        assert n["next"] is None


class TestCollect:
    def test_dir(self, lib):
        items = lib.collect([{"path": "Halu/0001", "kind": "dir"}])
        paths = [it["path"] for it in items]
        assert paths == ["Halu/0001/0001", "Halu/0001/0002"]

    def test_whole_volume(self, lib):
        items = lib.collect([{"path": "Halu", "kind": "dir"}])
        paths = [it["path"] for it in items]
        assert paths == [
            "Halu/0001/0001", "Halu/0001/0002", "Halu/0002/0001",
        ]

    def test_single_md(self, lib):
        items = lib.collect([{"path": "Halu/0001/0001", "kind": "md"}])
        assert [it["path"] for it in items] == ["Halu/0001/0001"]

    def test_dedup(self, lib):
        items = lib.collect([
            {"path": "Halu/0001", "kind": "dir"},
            {"path": "Halu/0001/0001", "kind": "md"},
        ])
        paths = [it["path"] for it in items]
        assert paths.count("Halu/0001/0001") == 1

    def test_missing_skipped(self, lib):
        items = lib.collect([{"path": "no/such", "kind": "md"}])
        assert items == []


class TestCountPaths:
    def test_single(self, lib):
        r = lib.count_paths(["Halu"])
        assert r["Halu"] == 3

    def test_root_counted(self, lib):
        """空串 = 根目录：显式传入就要统计（与其它目录同一套语义）。"""
        r = lib.count_paths(["", "Halu"])
        assert r[""] == 3            # 整库章节数
        assert r["Halu"] == 3
        assert lib.count_paths([]) == {}


class TestReadonlyToken:
    """只读身份：Library **不持有身份**（环境在 Session 资源里，身份归调用链）。

    token 是调用链级的（由调用方传入），放进进程级容器就是把两层身份混成一件；
    只读能力体现在 token 的权限集（DEFAULT_PERMISSIONS）里。
    """

    def test_lib_has_no_identity(self, lib):
        assert not hasattr(lib, "access_token")

    def test_default_token_is_readonly(self, default_token):
        info = Session.current().get[SecurityComponent]().lookup(default_token)
        assert info is not None
        # 只读：不含任何写路径
        assert not any(p.startswith(("open://", "json://", "read://"))
                       for p in info.permissions)
        assert "get://assets/**" in info.permissions
        assert "get://content/**" in info.permissions
        assert "url-bases://assets/**" in info.permissions

    def test_can_read_assets(self, lib, app_env, patch_env, default_token):
        """复现 userdata 日志里 export 失败的路径：环境由 Session 资源提供，
        身份由调用方传入，必须放行。"""
        app_env(assets=lib.assets_dir)
        patch_env(lib=lib)
        from pathlib import Path

        p = lib.assets_dir / "cache" / "x.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"hello")
        r = Session.current().get[UriRegistryComponent]().resolve(
            "get://assets/cache/x.txt", token=default_token)
        assert r.ok, r.data["message"]
        # 文件类内容统一是 open 的 IO（绝对路径），由调用方负责关闭
        assert r.kind == "open"
        with r.data as f:
            assert Path(f.name).is_absolute()
            assert f.read() == b"hello"

    def test_can_url_bases(self, lib, app_env, patch_env, default_token):
        app_env(assets=lib.assets_dir)
        patch_env(lib=lib)
        import json

        p = lib.assets_dir / "raw.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"bases": ["http://x"]}),
                     encoding="utf-8")
        r = Session.current().get[UriRegistryComponent]().resolve(
            "url-bases://assets/raw.json$bases?path=a.png",
            token=default_token)
        assert r.ok, r.data["message"]
        assert r.data == ["http://x/a.png"]

    def test_cannot_write_via_json(self, default_token):
        r = Session.current().get[UriRegistryComponent]().resolve("json://assets/x.json",
                                           token=default_token)
        assert not r.ok
        assert r.data["code"] == "unauthorized"

    def test_cannot_write_via_open(self, default_token):
        r = Session.current().get[UriRegistryComponent]().resolve(
            "open://assets/x.txt?mode=w", token=default_token)
        assert not r.ok
        assert r.data["code"] == "unauthorized"

    def test_cannot_reach_external(self, default_token):
        r = Session.current().get[UriRegistryComponent]().resolve(
            "get://external/http%3A%2F%2Fexample.com%2F",
            token=default_token)
        assert not r.ok
        assert r.data["code"] == "unauthorized"


# --------------------------------------------------------------------------- #
# collect：隐藏条目
# --------------------------------------------------------------------------- #

class TestCollectHidden:
    """导出 / 整库统计与列表同口径：`.` 前缀 = 不展示、不导出、不计入。"""

    def _make_hidden(self, content_root):
        d = content_root / ".cache"
        d.mkdir(exist_ok=True)
        (d / "stray.md").write_text(
            "---\ntitle: 隐藏\n---\n不应出现\n", encoding="utf-8")

    def test_hidden_dir_not_collected(self, lib, content_root):
        self._make_hidden(content_root)
        got = lib.collect([{"path": "", "kind": "dir"}])
        paths = [x["path"] for x in got]
        assert paths, "正常章节仍应被收集"
        assert all(not p.startswith(".") for p in paths)
        assert not any("stray" in p for p in paths)

    def test_hidden_md_target_skipped(self, lib, content_root):
        self._make_hidden(content_root)
        assert lib.collect([{"path": ".cache/stray", "kind": "md"}]) == []
