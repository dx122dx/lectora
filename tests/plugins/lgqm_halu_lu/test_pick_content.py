# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``pick-content`` 插件归一化策略测试。

插件目录名 ``lgqm.halu.lu`` 含 ``.`` / ``-``，不是合法 Python 包名——
用 ``importlib`` 从文件路径加载（与 ``PluginRoot.import_module`` 同机制）。
"""
from __future__ import annotations

import base64
import importlib.util
import logging
from datetime import date, datetime
from pathlib import Path

import pytest

from lectora.components.content.frontmatter import parse_front_matter
from lectora.components.content.model import Chapter
from lectora.components.content.vfs import VFS
from lectora.components.module import bundle as B
from lectora.components.module.bundle import Bundle, BundleGroup
from lectora.components.module.context import ModuleContext
from lectora.components.module.policy import RetryPolicy
from lectora.core.session import Session
from lectora.utils.console import NullSink
from lectora.utils.http import default_http
from tests._paths import PLUGINS
from tests.support import make_registry
from lectora.components.security.component import SecurityComponent

# --------------------------------------------------------------------------- #
# 动态加载插件模块
# --------------------------------------------------------------------------- #

_PLUGIN_MOD_PATH = (
    PLUGINS / "lgqm.halu.lu" / "modules" / "pick_content.py"
)


def _load_pick_content():
    spec = importlib.util.spec_from_file_location(
        "_test_pick_content", _PLUGIN_MOD_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_pc = _load_pick_content()
_normalize_image_links = _pc._normalize_image_links

# 从插件模块读 key —— 避免测试硬编码策略
_PARAM_KEY = _pc._PARAM_KEY
_CONSTANTS_KEY = _pc._CONSTANTS_KEY

Q = "ns:src"
PREFIX = f"url-bases://assets/sources/{Q}/@{_CONSTANTS_KEY}?path="


class TestKeys:
    """策略 key 的对外契约（防止无意改动）。"""

    def test_param_key(self):
        assert _PARAM_KEY == "image_bases"

    def test_constants_key(self):
        assert _CONSTANTS_KEY == "halu.image_bases"


class TestNormalizeImageLinks:
    def test_absolute(self):
        assert _normalize_image_links("![a](/x.png)", Q) == \
            f"![a]({PREFIX}x.png)"

    def test_relative(self):
        assert _normalize_image_links("![a](x.png)", Q) == \
            f"![a]({PREFIX}x.png)"

    def test_dot_slash(self):
        assert _normalize_image_links("![a](./x.png)", Q) == \
            f"![a]({PREFIX}x.png)"

    def test_slash_dot_slash(self):
        assert _normalize_image_links("![a](/./x.png)", Q) == \
            f"![a]({PREFIX}x.png)"

    def test_double_dot_slash(self):
        assert _normalize_image_links("![a](././x.png)", Q) == \
            f"![a]({PREFIX}x.png)"

    def test_external_unchanged(self):
        text = "![a](https://x/y.png)"
        assert _normalize_image_links(text, Q) == text

    def test_data_unchanged(self):
        text = "![a](data:image/png;base64,AA)"
        assert _normalize_image_links(text, Q) == text

    def test_multiple(self):
        src = "前 ![a](x.png) 中 ![b](y.png) 后"
        assert _normalize_image_links(src, Q) == (
            f"前 ![a]({PREFIX}x.png) 中 ![b]({PREFIX}y.png) 后"
        )

    def test_mixed_external_and_headless(self):
        src = "![a](https://x/y.png) ![b](/z.png)"
        got = _normalize_image_links(src, Q)
        assert "https://x/y.png" in got
        assert f"{PREFIX}z.png" in got

    def test_title_preserved(self):
        got = _normalize_image_links('![a](/x.png "标题")', Q)
        assert got == f'![a]({PREFIX}x.png "标题")'

    def test_chinese_path_encoded(self):
        got = _normalize_image_links("![a](/中文.png)", Q)
        assert "%E4%B8%AD%E6%96%87" in got

    def test_non_image_link_untouched(self):
        src = "[跳转](/some/page.md)"
        assert _normalize_image_links(src, Q) == src

    def test_idempotent(self):
        src = "![a](/x.png) ![b](https://y/z.png) ![c](./w.png)"
        once = _normalize_image_links(src, Q)
        twice = _normalize_image_links(once, Q)
        assert once == twice

    def test_empty_qualified_returns_input(self):
        src = "![a](/x.png)"
        assert _normalize_image_links(src, "") == src

    def test_empty_url_skipped(self):
        src = "![a]()"
        assert _normalize_image_links(src, Q) == src

    def test_dotdot_raises(self):
        with pytest.raises(ValueError):
            _normalize_image_links("![a](../x.png)", Q)

    def test_dotdot_middle_raises(self):
        with pytest.raises(ValueError):
            _normalize_image_links("![a](a/../b.png)", Q)

    def test_dotdot_after_strip_raises(self):
        with pytest.raises(ValueError):
            _normalize_image_links("![a](/a/../../b.png)", Q)
            
# 常量：与插件内的 _CACHE_PREFIX 对齐
_CACHE_PREFIX = _pc._CACHE_PREFIX


# 最小合法 1×1 PNG
_PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d4944415478da63f8cfc0f01f00050001ff9d5f0d"
    "5c0000000049454e44ae426082"
)
@pytest.fixture
def saver(tmp_path, app_env, root_token):
    """图片落盘器（``ctx.save_image``）：环境由 Session 资源提供。

    插件不再接触 assets_dir —— 落盘走 ``open://assets/cache/...``，
    身份是本次执行显式签发的 token。
    """
    from lectora.components.content.vfs import VFS
    from lectora.utils.http import default_http
    from lectora.components.module.context import ModuleContext

    app_env(assets=tmp_path / "assets")
    tok = Session.current().get[SecurityComponent]().derive(
        root_token, ["get://assets/**", "open://assets/cache/**"],
        note="test-pick")
    return ModuleContext(vfs=VFS(tmp_path / "content"),
                         http=default_http(), registry=make_registry(), access_token=tok).save_image


_PNG_DATA_URI = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQImWP4z8Dw"
    "HwAChwEB/2z+5QAAAABJRU5ErkJggg=="
)
# 与上面那个不同的 1×1 gif（常见粘贴占位）
_GIF_DATA_URI = (
    "data:image/gif;base64,"
    "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
)


class TestDataUri:
    def test_data_uri_written_to_cache(self, tmp_path, saver):
        assets = tmp_path / "assets"
        out = _normalize_image_links(f"![x]({_PNG_DATA_URI})", Q, saver=saver)
        # 检查 src 被替换
        assert _CACHE_PREFIX in out
        assert "data:" not in out
        # 检查文件确实落盘，且内容与 data URI 的 base64 载荷一致
        files = list((assets / "cache").glob("*.png"))
        assert len(files) == 1
        expected = base64.b64decode(_PNG_DATA_URI.split(",", 1)[1])
        assert files[0].read_bytes() == expected

    def test_data_uri_idempotent(self, tmp_path, saver):
        assets = tmp_path / "assets"
        once = _normalize_image_links(f"![x]({_PNG_DATA_URI})", Q, saver=saver)
        twice = _normalize_image_links(once, Q, saver=saver)
        assert once == twice
        # 只落盘一次
        assert len(list((assets / "cache").glob("*.png"))) == 1

    def test_different_data_uris_different_files(self, tmp_path, saver):
        assets = tmp_path / "assets"
        text = f"![a]({_PNG_DATA_URI}) ![b]({_GIF_DATA_URI})"
        _normalize_image_links(text, Q, saver=saver)
        cache = assets / "cache"
        assert len(list(cache.glob("*.png"))) == 1
        assert len(list(cache.glob("*.gif"))) == 1

    def test_no_saver_keeps_original(self):
        """没给落盘器（无 token / 无环境）→ 保持原样，不报错。"""
        out = _normalize_image_links(f"![x]({_PNG_DATA_URI})", Q)
        assert _PNG_DATA_URI in out

    def test_saver_without_permission_keeps_original(self, tmp_path, app_env,
                                                     root_token):
        """有环境但 token 未授权写 cache → 保持原样（拒绝而非直写）。"""
        from lectora.components.content.vfs import VFS
        from lectora.utils.http import default_http
        from lectora.components.module.context import ModuleContext

        app_env(assets=tmp_path / "assets")
        tok = Session.current().get[SecurityComponent]().derive(
            root_token, ["get://assets/**"], note="test-pick-ro")
        saver = ModuleContext(vfs=VFS(tmp_path / "content"),
                              http=default_http(), registry=make_registry(),
                              access_token=tok).save_image
        out = _normalize_image_links(f"![x]({_PNG_DATA_URI})", Q, saver=saver)
        assert _PNG_DATA_URI in out
        assert not (tmp_path / "assets" / "cache").exists()

    def test_broken_data_uri_kept(self, tmp_path, saver):
        bad = "data:image/png;base64,!!not-base64!!"
        out = _normalize_image_links(f"![x]({bad})", Q, saver=saver)
        assert bad in out

    def test_non_image_data_uri_kept(self, tmp_path, saver):
        s = "data:text/plain;base64,aGVsbG8="
        out = _normalize_image_links(f"![x]({s})", Q, saver=saver)
        assert s in out

    def test_data_uri_and_headless_coexist(self, tmp_path, saver):
        text = f"![a]({_PNG_DATA_URI}) ![b](/x/y.png)"
        out = _normalize_image_links(text, Q, saver=saver)
        assert _CACHE_PREFIX in out
        assert f"{PREFIX}x/y.png" in out

    def test_normal_link_untouched(self, tmp_path, saver):
        s = "[跳转](/some/page.md)"
        out = _normalize_image_links(s, Q, saver=saver)
        assert out == s


_normalize = _pc._normalize


class TestNormalizeFrontMatter:
    """``_normalize`` 的 front matter 归置：核心键留顶层，其余进 ``extra``。

    视图只透传 ``extra``，不再逐个识别 volume/chapter/zid/aid——
    内容侧必须先把它们折进去，否则读端看不到。
    """

    def test_business_fields_folded_into_extra(self):
        raw = ("---\ntitle: 第一章\nvolume: '0001'\nchapter: '0002'\n"
               "zid: 2285\naid: 9025\nauthor: 张三\n"
               "date: 2011-09-09 20:09:38\n---\n正文\n")
        meta = parse_front_matter(_normalize(raw, "0002", ""))
        assert meta["title"] == "第一章"
        assert meta["author"] == "张三"
        assert meta["date"] == datetime(2011, 9, 9, 20, 9, 38)
        assert "volume" not in meta and "zid" not in meta
        assert meta["extra"] == {"volume": "0001", "chapter": "0002",
                                 "zid": 2285, "aid": 9025}

    def test_unknown_fields_folded_into_extra(self):
        raw = "---\ntitle: t\nlastmod: 2020-01-01\nweird: {a: 1}\n---\n正文\n"
        meta = parse_front_matter(_normalize(raw, "t", ""))
        assert meta["extra"] == {"lastmod": date(2020, 1, 1),
                                 "weird": {"a": 1}}

    def test_title_added_when_missing(self):
        raw = "---\nauthor: 张三\n---\n正文\n"
        meta = parse_front_matter(_normalize(raw, "未命名", ""))
        assert meta["title"] == "未命名"

    def test_no_front_matter_gets_title(self):
        meta = parse_front_matter(_normalize("正文\n", "t", ""))
        assert meta == {"title": "t"}

    def test_idempotent(self):
        raw = "---\ntitle: t\nzid: 1\n---\n正文\n"
        once = _normalize(raw, "t", "")
        assert _normalize(once, "t", "") == once

    def test_invalid_yaml_kept(self):
        raw = "---\ntitle: t\nbroken: [\n---\n正文\n"
        out = _normalize(raw, "t", "")
        assert "broken: [" in out
        assert "正文" in out


def _run_pick(roots: list[Path], tmp_path: Path) -> list[Chapter]:
    ctx = ModuleContext(
        vfs=VFS(tmp_path / "content"), http=default_http(),
        registry=make_registry(), progress=NullSink(),
        retry=RetryPolicy(max_times=1, delay=0.0),
        log=logging.getLogger("test.pick_content"), params={},
    )
    group = BundleGroup(
        items=[Bundle(data=root, meta={"kind": B.BUILTIN_DIRECTORY})
               for root in roots],
        meta={"kind": B.BUILTIN_DIRECTORY},
    )
    out = _pc.PICK_CONTENT.run(group, ctx)
    return [b.data for b in out.items]


class TestPickContentRel:
    """章节 rel 必须是相对各根目录的 POSIX 路径，卷索引要被识别为卷。"""

    def test_rel_relative_to_root_and_volume_flags(self, tmp_path):
        root = tmp_path / "_content"
        (root / "0001").mkdir(parents=True)
        (root / "0001" / "_index.md").write_text(
            "---\ntitle: 卷一\n---\n", encoding="utf-8")
        (root / "0001" / "0002.md").write_text("正文\n", encoding="utf-8")
        (root / "_index.md").write_text(
            "---\ntitle: 总卷\n---\n", encoding="utf-8")

        chapters = _run_pick([root], tmp_path)

        assert {ch.rel: ch.is_volume for ch in chapters} == {
            "0001": True, "0001/0002": False, "": True,
        }
        assert all(str(root) not in ch.rel for ch in chapters)

    def test_each_root_keeps_its_own_base(self, tmp_path):
        a, b = tmp_path / "a", tmp_path / "b"
        a.mkdir()
        b.mkdir()
        (a / "x.md").write_text("甲\n", encoding="utf-8")
        (b / "x.md").write_text("乙\n", encoding="utf-8")

        chapters = _run_pick([a, b], tmp_path)

        assert [ch.rel for ch in chapters] == ["x", "x"]
