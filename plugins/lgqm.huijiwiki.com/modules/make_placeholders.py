# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""make-placeholders：把列表页条目渲染成占位符章节。

表头文案、标签来源、文件名规则都是本插件的内容约定：换站点只改这里，
``builtin:create-placeholder`` 不感知任何一项。
"""
from __future__ import annotations

from typing import Any, Optional, Required, TypedDict
from urllib.parse import urljoin

from lectora.utils.console import stage
from lectora.components.content.frontmatter import front_matter
from lectora.components.content.model import Chapter
from lectora.components.module import bundle as B
from lectora.components.module.bundle import Bundle, BundleGroup
from lectora.components.module.context import ModuleContext
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.module.policy import ParallelPolicy, RetryPolicy
from lectora.components.pipeline.guards import only_as_group

#: (记录键, 表头文案)；元组顺序即表格行顺序
_FIELDS = (
    ("author", "作者"),
    ("keywords", "内容关键词"),
    ("regions", "主要涉及"),
    ("start", "起更时间"),
    ("updated", "最近更新"),
    ("status", "状态"),
    ("promoted", "转正状态"),
    ("words", "字数(千字)"),
    ("award", "获得奖项"),
)

#: 每条作品都带的基础标签
_BASE_TAGS = ("同人",)
#: 值直接进 tags 的字段
_TAG_KEYS = ("status", "promoted", "award")


def _absolute(link: str, base: str) -> str:
    """列表页里的相对链接 → 绝对 URL；空链接返回 ``""``（不抓站点根）。"""
    link = str(link or "")
    if not link:
        return ""
    if "://" in link or link.startswith("//"):
        return link
    base = str(base or "").rstrip("/")
    return urljoin(base + "/", link) if base else link


def _render(rec: dict, rel: str, url: str) -> Chapter:
    title = str(rec.get("title") or "").strip() or "未命名"
    author = str(rec.get("author") or "").strip()

    tags: list[str] = list(_BASE_TAGS)
    for k in _TAG_KEYS:
        v = str(rec.get(k) or "").strip()
        if v and v not in tags:
            tags.append(v)

    fm: dict[str, Any] = {"title": title}
    if author:
        fm["author"] = author
    if tags:
        fm["tags"] = tags

    lines = ["| 字段 | 内容 |", "| --- | --- |"]
    for key, label in _FIELDS:
        lines.append(f"| {label} | {rec.get(key) or '—'} |")
    lines.append("")
    if url:
        lines.append(f"原文链接：<{url}>")
        lines.append("")
        lines.append("*（正文将在首次打开时自动抓取并缓存到本地）*")
        lines.append("")

    return Chapter.from_raw(rel, front_matter(fm) + "\n" + "\n".join(lines))


@only_as_group(kind=B.BUILTIN_PATH,
               msg="make-placeholders 需要 path 组（每项一条链接记录）")
def _run_make_placeholders(group: BundleGroup[Any],
                           ctx: ModuleContext[_MakePlaceholdersParams]) -> BundleGroup[Any]:
    pipeline = ctx.params.get("pipeline")
    if not isinstance(pipeline, list) or not pipeline:
        raise ValueError("make-placeholders 需要 pipeline 参数")

    items: list = [b.data for b in group.items]
    wiki_base = str(group.meta.get("wiki_base") or "")
    out: list[dict[str, Any]] = []
    used: set[str] = set()

    with stage(ctx.progress, "生成占位符", total=len(items)) as st:
        for idx, rec in enumerate(items, 1):
            if isinstance(rec, str):
                rec = {"link": rec}
            seq = str(rec.get("seq") or "").strip()
            base = seq.zfill(4) if seq.isdigit() else f"{idx:04d}"
            rel = base
            n = 1
            while rel in used:
                n += 1
                rel = f"{base}_{n}"
            used.add(rel)

            url = _absolute(str(rec.get("link") or ""), wiki_base)
            out.append({
                "pipeline": pipeline,
                "param": {0: {"url": url}} if url else {},
                "chapter": _render(rec, rel, url),
            })
            st.update(done=idx, current=rel)

    return BundleGroup(
        items=[Bundle(data=rec, meta={"kind": B.BUILTIN_PLACEHOLDER_META})
               for rec in out],
        meta={"kind": B.BUILTIN_PLACEHOLDER_META, "n_md": len(out)})


class _MakePlaceholdersParams(TypedDict, total=False):
    pipeline: Required[list[Any]]
    retry: dict[str, Any]


MAKE_PLACEHOLDERS = Module(
    manifest=ModuleManifest(
        id="make-placeholders",
        name="建占位符条目",
        io={B.BUILTIN_PATH: B.BUILTIN_PLACEHOLDER_META},
        description="把列表页条目渲染成占位符章节（表格、标签、原文链接）",
        params=_MakePlaceholdersParams,
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_make_placeholders,
)
