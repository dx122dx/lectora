# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""sudugu 测试的共享装置：插件模块加载、站点样本与上下文构造。"""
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

_PLUG_DIR = PLUGINS / "sudugu"
_MOD_DIR = _PLUG_DIR / "modules"
_PKG = "sdgmods"

# 让 `plugins.sudugu.add_book` 这类绝对导入可达（repo 根未必在 sys.path）
_REPO_ROOT = ROOT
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
from lectora.components.security.component import SecurityComponent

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
    tok = Session.current().get[SecurityComponent]().derive(
        root_token, _SOURCE_PERMISSIONS, kind=TokenKind.EPHEMERAL,
        name=None, note="test:sudugu")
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
