# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""process-html 回归测试。

关键回归：
    - 单页分章 → 卷 rel 必须是 ""（**不是** "0001/_index"）
    - 多页分章 → 卷 rel 必须是 "0001" / "0002"（**不带** "/_index"）
    - 所有产出章节必须带 front matter
"""
from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from lectora.components.module.builtins.transform import PROCESS_HTML
from lectora.components.module import bundle as B
from lectora.components.content.model import Chapter
from lectora.components.module.bundle import Bundle, BundleGroup
from lectora.components.module.context import ModuleContext

# 含 3 个 h2，正好达到默认 min_sections=3
_HTML_SPLITTABLE = """
<html><body>
<div class="mw-parser-output">
<h1 class="firstHeading">测试标题</h1>
<p>引言</p>
<h2>甲</h2><p>a</p>
<h2>乙</h2><p>b</p>
<h2>丙</h2><p>c</p>
</div>
</body></html>
"""

# 只有 1 个 h2，不足分章阈值
_HTML_ONE_SECTION = """
<html><body>
<div class="mw-parser-output">
<h1 class="firstHeading">标题</h1>
<h2>唯一</h2><p>x</p>
</div>
</body></html>
"""


def _run(root: Path, ctx: ModuleContext) -> list[Chapter]:
    """跑 process-html，断言返回章节组并取出章节列表。"""
    out = PROCESS_HTML.run(
        Bundle(data=root, meta={"kind": B.BUILTIN_DIRECTORY}), ctx)
    assert isinstance(out, BundleGroup), \
        f"应返回 BundleGroup，实际 {type(out).__name__}"
    return [cast(Chapter, b.data) for b in out.items]


def _setup_single(tmp_content: Path, html: str) -> Path:
    root = tmp_content / "pages"
    root.mkdir(parents=True, exist_ok=True)
    (root / "page.html").write_text(html, encoding="utf-8")
    return root


def _setup_multi(tmp_content: Path, html: str, n: int) -> Path:
    root = tmp_content / "pages"
    root.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        d = root / f"{i:04d}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "page.html").write_text(html, encoding="utf-8")
    return root


# --------------------------------------------------------------------------- #
# 单页分章
# --------------------------------------------------------------------------- #

def test_h2_split_single_page_volume_rel_empty(tmp_content, ctx):
    root = _setup_single(tmp_content, _HTML_SPLITTABLE)
    ctx.params = {"split_on": "h2", "min_sections": 3}
    out = _run(root, ctx)
    rels = {c.rel for c in out}

    assert "" in rels
    assert "0001/_index" not in rels
    assert "_index" not in rels

    vol = next(c for c in out if c.rel == "")
    assert vol.is_volume


def test_h2_split_single_page_chapters(tmp_content, ctx):
    root = _setup_single(tmp_content, _HTML_SPLITTABLE)
    ctx.params = {"split_on": "h2", "min_sections": 3}
    out = _run(root, ctx)

    chs = [c for c in out if not c.is_volume]
    assert len(chs) >= 3
    for ch in chs:
        assert ch.raw.startswith("---")
        assert "title:" in ch.raw
        assert ch.title


# --------------------------------------------------------------------------- #
# 多页分章
# --------------------------------------------------------------------------- #

def test_h2_split_multi_page_volume_rel_is_dir(tmp_content, ctx):
    root = _setup_multi(tmp_content, _HTML_SPLITTABLE, 2)
    ctx.params = {"split_on": "h2", "min_sections": 3}
    out = _run(root, ctx)
    rels = {c.rel for c in out}

    assert "0001" in rels
    assert "0002" in rels
    assert "0001/_index" not in rels
    assert "0002/_index" not in rels

    vols = {c.rel for c in out if c.is_volume}
    assert vols == {"0001", "0002"}


def test_h2_split_multi_page_chapters_under_page(tmp_content, ctx):
    root = _setup_multi(tmp_content, _HTML_SPLITTABLE, 2)
    ctx.params = {"split_on": "h2", "min_sections": 3}
    out = _run(root, ctx)
    rels = {c.rel for c in out}

    for page in ("0001", "0002"):
        for j in ("0001", "0002", "0003"):
            assert f"{page}/{j}" in rels, f"缺少 {page}/{j}"


# --------------------------------------------------------------------------- #
# 不分章
# --------------------------------------------------------------------------- #

def test_h2_below_threshold_single_chapter(tmp_content, ctx):
    root = _setup_single(tmp_content, _HTML_ONE_SECTION)
    ctx.params = {"split_on": "h2", "min_sections": 3}
    out = _run(root, ctx)
    assert len(out) == 1
    ch = out[0]
    assert ch.rel == ""
    assert not ch.is_volume
    assert ch.title


def test_no_split_param_single_chapter(tmp_content, ctx):
    root = _setup_single(tmp_content, _HTML_SPLITTABLE)
    ctx.params = {}
    out = _run(root, ctx)
    assert len(out) == 1
    assert out[0].rel == ""
    assert not out[0].is_volume


# --------------------------------------------------------------------------- #
# 错误
# --------------------------------------------------------------------------- #

def test_no_pages_raises(tmp_content, ctx):
    root = tmp_content / "empty"
    root.mkdir(parents=True)
    ctx.params = {}
    with pytest.raises(RuntimeError):
        _run(root, ctx)