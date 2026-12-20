# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``fill-chapters``：对缺正文的章节回退到单页 HTML。

触发条件只有一种 —— 某个 TXT 分包没能下载下来（网络 / 风控 / 分包缺失）。
此时那几章的 body 是空的，这里按目录里的 URL 去抓单页，并自动跟随
``<div class="prenext">`` 里的「下一页」（长章被切成 ``-<n>.html`` 多页）。

请求同样走 :mod:`.common` 的节流；首页就遇到 403 / 404 等致命状态码会直接
抛错中止，不做无脑重试。但**跟页过程中**中间某一分页页失败时不中止整本 —— 保留
已抓到的页、放弃后续分页页（宁可这一章少几段，也不要因一页被限流把整本废掉）。
"""
from __future__ import annotations

import re
from typing import Any, TypedDict
from urllib.parse import urljoin, urlsplit

from lectora.utils.console import stage
from lectora.components.content.model import Chapter
from lectora.components.module import bundle as B
from lectora.components.module.bundle import Bundle, BundleGroup
from lectora.components.module.context import ModuleContext
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.module.policy import ParallelPolicy, RetryPolicy
from lectora.components.pipeline.guards import only_as_group

from .common import (DEFAULT_JITTER, DEFAULT_MIN_INTERVAL,
                     DEFAULT_READ_TIMEOUT, FetchError, SiteResolver, anchors,
                     clean_text, decode_bytes, div_by_class, div_region,
                     strip_tags)
from .txt import build_chapter

_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.DOTALL | re.IGNORECASE)
_SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1>",
                        re.DOTALL | re.IGNORECASE)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_CON_RE = re.compile(r'<div[^>]*class="[^"]*\bcon\b[^"]*"[^>]*>',
                     re.IGNORECASE)
# 章节页路径：``/<bid>/<cid>.html`` 或 ``/<bid>/<cid>-<n>.html``
_PAGE_PATH_RE = re.compile(r"^/(\d+)/(\d+)(?:-(\d+))?\.html$")
_DEFAULT_MAX_PAGES = 20


# --------------------------------------------------------------------------- #
# 解析（纯函数）
# --------------------------------------------------------------------------- #

def extract_chapter_body(html: str) -> list[str]:
    """章节页 → 段落列表；正文容器是 ``<div class="con">``。"""
    region = div_region(html, _CON_RE)
    if not region:
        return []
    region = _SCRIPT_RE.sub("", region)
    paras = [clean_text(p) for p in _P_RE.findall(region)]
    paras = [p for p in paras if p]
    if paras:
        return paras
    # 没有 <p>：退回整块去标签 + <br> 换行
    flat = strip_tags(_BR_RE.sub("\n", region))
    return [x.strip() for x in flat.split("\n") if x.strip()]


def extract_next_page(html: str) -> str:
    """``<div class="prenext">`` 里「下一页」的 href（可能是相对路径）。

    **只认「下一页」** —— 「下一章」是另一章的入口，跟着它走会把下一章的
    正文掺进来。文件名形态（``<cid>-<n>.html``）在调用方还会再校验一道。
    """
    region = div_by_class(html, "prenext")
    if not region:
        return ""
    for href, text in anchors(region):
        if "下一页" in text or text.strip() == "下页":
            return href
    return ""


def is_page_of(href: str, current: str) -> bool:
    """``href`` 是不是 ``current`` 这一章本身 / 后续分页。

    形态 ``/<bid>/<cid>.html`` 与 ``/<bid>/<cid>-<n>.html`` 才算同一章；
    「下一章」的链接是 ``/<bid>/<cid2>.html``，cid 不同 → 直接排除。
    """
    a = _PAGE_PATH_RE.match(urlsplit(urljoin(current, href)).path)
    b = _PAGE_PATH_RE.match(urlsplit(current).path)
    if not a or not b:
        return False
    return a.group(1) == b.group(1) and a.group(2) == b.group(2)


def fetch_chapter_pages(url: str, *, resolver: SiteResolver, referer: str,
                        max_pages: int) -> list[list[str]]:
    """抓一章的全部页（首页 + 后续分页），返回每页的段落列表。

    长章会被切成 ``-<n>.html`` 多页；这里跟随到下一章为止。翻页过程中：

    - 首页就抓不到（致命状态码 / 404）→ 直接抛错，交给调用方判「该章取不到」；
    - 中间某一页抓不到 → **不**中止整本，保留已抓到的页、放弃后续分页页
      （宁可这一章少几段，也不要因为一页被限流就把整本 999 章全废掉）。
    """
    pages: list[list[str]] = []
    seen: set[str] = set()
    cur = url
    first = True
    for _ in range(max(1, max_pages)):
        if cur in seen:
            break
        seen.add(cur)
        try:
            html = decode_bytes(resolver.page_abs(cur, referer=referer)[0])
        except FetchError:
            if first or not pages:
                raise
            break
        first = False
        paras = extract_chapter_body(html)
        if paras:
            pages.append(paras)
        nxt = extract_next_page(html)
        if not nxt or not is_page_of(nxt, cur):
            break
        joined = urljoin(cur, nxt)
        if not joined or joined in seen:
            break
        cur = joined
    return pages


# --------------------------------------------------------------------------- #
# 模块
# --------------------------------------------------------------------------- #

@only_as_group(kind=B.BUILTIN_CHAPTER, data=Chapter,
               msg="fill-chapters 需要 chapter bundle")
def _run_fill_chapters(group: BundleGroup[Any],
                       ctx: ModuleContext[_FillChaptersParams]) -> BundleGroup[Any]:
    chapters: list[Chapter] = [b.data for b in group.items]
    params = ctx.params
    toc = list(group.meta.get("toc") or [])
    base = str(group.meta.get("base_url") or "").rstrip("/")
    book_url = str(group.meta.get("book_url") or "")
    author = str(group.meta.get("author") or "")

    missing: list[int] = [
        i for i, ch in enumerate(chapters)
        if not ch.is_volume and not (ch.body or "").strip()]
    if not missing:
        return group

    if not bool(params.get("html_fallback", True)):
        raise RuntimeError(
            f"{len(missing)} 章缺正文，而 html_fallback=false —— 已中止")

    max_pages = int(params.get("max_pages") or _DEFAULT_MAX_PAGES)
    min_interval = float(params.get("min_interval") or DEFAULT_MIN_INTERVAL)
    jitter = float(params.get("jitter") or DEFAULT_JITTER)
    read_timeout = float(params.get("read_timeout") or DEFAULT_READ_TIMEOUT)
    resolver = SiteResolver(ctx, min_interval=min_interval, jitter=jitter,
                            read_timeout=read_timeout)
    if base:
        resolver.adopt(base)

    ctx.log.info(f"{len(missing)} 章改用单页 HTML 回退")
    filled = 0
    with stage(ctx.progress, "补齐缺失章节", total=len(missing)) as st:
        for k, idx in enumerate(missing, 1):
            entry = toc[idx] if idx < len(toc) else None
            if not entry or not entry.get("url"):
                raise RuntimeError(
                    f"第 {idx + 1} 章缺正文，且目录里没有对应链接")
            href = str(entry["url"])
            url = (base + href if href.startswith("/")
                   else urljoin(base + "/", href))
            title = str(entry.get("title") or chapters[idx].title or "")
            pages = fetch_chapter_pages(
                url, resolver=resolver, referer=book_url or (base + "/"),
                max_pages=max_pages)
            if not pages:
                raise RuntimeError(f"单页回退失败：{title}（{url}）取不到正文")
            body = "\n\n".join(p for page in pages for p in page)
            chapters[idx] = build_chapter(
                chapters[idx].rel, title, author, body)
            group.items[idx].data = chapters[idx]
            filled += 1
            st.update(done=k, current=title)

    ctx.log.info(f"已补齐 {filled} 章")
    meta = dict(group.meta)
    meta["kind"] = B.BUILTIN_CHAPTER
    meta["missing"] = []
    meta["filled"] = filled
    return BundleGroup(items=group.items, meta=meta)


class _FillChaptersParams(TypedDict, total=False):
    html_fallback: bool
    max_pages: int
    min_interval: float
    jitter: float
    read_timeout: float
    retry: dict[str, Any]


FILL_CHAPTERS = Module(
    manifest=ModuleManifest(
        id="fill-chapters",
        name="补齐章节",
        io={B.BUILTIN_CHAPTER: B.BUILTIN_CHAPTER},
        description="对缺正文的章节回退单页 HTML（自动跟随分页）",
        params=_FillChaptersParams,
        user_params=["html_fallback"],
        parallel=ParallelPolicy(mode="raw", exclusive=True),
        retry=RetryPolicy(max_times=3, delay=3.0),
    ),
    run=_run_fill_chapters,
)


__all__ = ["FILL_CHAPTERS", "extract_chapter_body", "extract_next_page",
           "fetch_chapter_pages"]
