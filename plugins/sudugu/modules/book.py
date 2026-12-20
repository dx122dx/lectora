# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``get-book``：抓书籍页 + TXT 分包索引。

产出 ``sudugu:book`` bundle（data 是一个 dict）：

    {
      "base_url", "book_id", "book_url",
      "title", "author", "category", "status", "words", "intro",
      "toc":   [{"title": "第一章", "url": "/51/3194.html"}, ...],   # 权威目录
      "parts": [{"p": 1, "label": "...", "url": "/txt/?id=51&p=1",
                 "range": (1, 500)}, ...],                          # TXT 分包
    }

``toc`` 来自书籍页的 ``<div id="list">``（书籍页顶部的「最新三章节」在另一个
区块里，不取）；后续切章**以它为准** —— TXT 只是正文来源。

书籍页目录是**分页**的：首屏即 ``/book_id/``，后续页为相对路径 ``p-2.html``、
``p-3.html``…（末页的「下一页」是禁用的 ``<span>``，不以 404 判定终止）。
``collect_toc`` 从首屏跟随分页拼出完整目录，否则长书（如 999 + 819 = 1818 章）
只会拿到第一页的 999 条，导致 ``split-txt`` 把后续章节全堆进最后一个文件。
"""
from __future__ import annotations

import re
from typing import Any, Optional, Required, TypedDict
from urllib.parse import urljoin, urlsplit

from lectora.components.module.bundle import Bundle
from lectora.components.module.context import ModuleContext
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.module.policy import ParallelPolicy, RetryPolicy
from lectora.components.pipeline.guards import optional_bundle

from .common import (BASE_URL, DEFAULT_JITTER, DEFAULT_MIN_INTERVAL,
                     DEFAULT_READ_TIMEOUT, SiteResolver, anchors, clean_text,
                     decode_bytes, div_by_class, div_by_id)

BOOK_KIND = "sudugu:book"

_H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.DOTALL | re.IGNORECASE)
_I_RE = re.compile(r"<i[^>]*>(.*?)</i>", re.DOTALL | re.IGNORECASE)
_SPAN_RE = re.compile(r"<span[^>]*>(.*?)</span>", re.DOTALL | re.IGNORECASE)
_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.DOTALL | re.IGNORECASE)
_CHAPTER_URL_RE = re.compile(r"^/(\d+)/(\d+)\.html$")
_ID_IN_URL_RE = re.compile(r"/(\d+)/?$")
# 封面图：书籍信息区块（class="item"）里的 <img src>
_IMG_SRC_RE = re.compile(r'<img\b[^>]*\bsrc\s*=\s*(["\'])(.*?)\1',
                         re.IGNORECASE)
# 最后更新：目录标题栏 <h2 id="dir"><span>更新时间：...</span>
_DIR_H2_RE = re.compile(r'<h2\b[^>]*\bid\s*=\s*(["\'])dir\1[^>]*>(.*?)</h2>',
                        re.DOTALL | re.IGNORECASE)
_UPDATED_RE = re.compile(r"更新时间\s*[:：]\s*([0-9\-: ]+)")


# --------------------------------------------------------------------------- #
# 解析（纯函数，便于离线单测）
# --------------------------------------------------------------------------- #

def parse_book_page(html: str) -> dict[str, Any]:
    """书籍页 → 元数据 dict（不含 toc / parts）。"""
    item = div_by_class(html, "itemtxt")
    if not item:
        raise ValueError("书籍页未找到 .itemtxt 区块（站点结构变化？）")

    m = _H1_RE.search(item)
    if not m:
        raise ValueError("书籍页未找到书名标题（<h1>）")
    inner = m.group(1)

    words = ""
    im = _I_RE.search(inner)
    if im:
        words = clean_text(im.group(1))

    titled = [t for _href, t in anchors(inner) if t]
    if titled:
        title = titled[-1]
    else:
        no_i = _I_RE.sub("", inner)
        title = clean_text(no_i)
    if not title:
        raise ValueError("书籍页解析不到书名")

    author = ""
    for href, text in anchors(item):
        if text.startswith("作者") and ("：" in text or ":" in text):
            author = re.split(r"[:：]", text, maxsplit=1)[-1].strip()
            break
    if not author:
        for href, text in anchors(item):
            if "zuozhe" in href:
                author = re.split(r"[:：]", text, maxsplit=1)[-1].strip()
                break

    spans = [clean_text(s) for s in _SPAN_RE.findall(item)]
    spans = [s for s in spans if s]

    intro_lines = [clean_text(p) for p in _P_RE.findall(
        div_by_class(html, "des"))]
    intro = "\n\n".join(x for x in intro_lines if x)

    # 封面图：书籍信息区块（class="item"）里的 <img src>
    cover = ""
    item_div = div_by_class(html, "item")
    if item_div:
        m = _IMG_SRC_RE.search(item_div)
        if m:
            cover = m.group(2).strip()

    # 最后更新：目录标题栏 <h2 id="dir"><span>更新时间：...</span>
    updated = ""
    h2 = _DIR_H2_RE.search(html)
    if h2:
        m = _UPDATED_RE.search(h2.group(2))
        if m:
            updated = m.group(1).strip()

    return {
        "title": title,
        "author": author,
        "words": words,
        "status": spans[0] if len(spans) > 0 else "",
        "category": spans[1] if len(spans) > 1 else "",
        "intro": intro,
        "updated": updated,
        "cover": cover,
    }


def parse_toc(html: str) -> list[dict[str, str]]:
    """书籍页 ``<div id="list">`` → 单页权威目录。"""
    region = div_by_id(html, "list")
    if not region:
        raise ValueError('书籍页未找到目录区 <div id="list">')
    out: list[dict[str, str]] = []
    for href, text in anchors(region):
        if not _CHAPTER_URL_RE.match(href):
            continue
        out.append({"title": text, "url": href})
    if not out:
        raise ValueError("目录区里没有解析到任何章节链接")
    return out


# 目录分页导航：站点用相对路径 ``p-N.html``（首屏即 ``/book_id/`` 本身）。
# 末页的「下一页」是禁用的 ``<span>``（无 href），所以「导航里没有下一页
# 链接」= 已是末页，不能靠 404 判断（不存在的 ``p-N.html`` 会被服务端回退到
# 首屏，导致无限循环）。
_TOC_NEXT_TEXT = ("下一页", "下页", "后页")
_TOC_NEXT_HREF = re.compile(r"^p-\d+\.html$")


def extract_next_toc_page(html: str) -> str:
    """在分页导航（``<div class="pages">``）里找「下一页」链接。

    返回相对 href（如 ``p-2.html``，去掉 ``#dir`` 锚点）；末页返回 ``""``。
    """
    nav = div_by_class(html, "pages")
    if not nav:
        return ""
    for href, text in anchors(nav):
        base = href.split("#")[0]
        if any(k in text for k in _TOC_NEXT_TEXT) and _TOC_NEXT_HREF.match(base):
            return base
    return ""


def collect_toc(first_html: str, base_url: str, *, fetch_page) -> list[dict]:
    """从书籍页（第 1 页）出发，跟随目录分页，拼出**完整**权威目录。

    ``fetch_page(url) -> html(str)`` 由调用方提供（真实场景是带节流/重试的
    抓取）。遇到末页（导航无「下一页」链接）即停；带去重 + 环路防护：若某
    页与已见页重复（如服务端把不存在的 ``p-N.html`` 回退成首屏），停止跟随。
    """
    toc = parse_toc(first_html)
    seen: set[str] = {base_url.rstrip("/") + "/"}
    seen_first: set[str] = {toc[0]["url"]} if toc else set()
    page = first_html
    while True:
        nxt = extract_next_toc_page(page)
        if not nxt:
            break
        url = urljoin(base_url, nxt)
        if url in seen:
            break
        seen.add(url)
        html = fetch_page(url)
        more = parse_toc(html)
        if not more or more[0]["url"] in seen_first:
            break
        seen_first.add(more[0]["url"])
        toc.extend(more)
        page = html
    return toc


def parse_txt_parts(html: str, book_id: str = "") -> list[dict[str, Any]]:
    """``txt.html`` → TXT 分包列表（按 ``p`` 升序）。"""
    region = div_by_id(html, "list")
    if not region:
        raise ValueError('TXT 索引页未找到 <div id="list">')
    out: list[dict[str, Any]] = []
    for href, text in anchors(region):
        m = re.match(r"^/txt/\?id=(\d+)&p=(\d+)$", href)
        if not m:
            continue
        if book_id and m.group(1) != str(book_id):
            continue
        out.append({"p": int(m.group(2)), "label": text, "url": href})
    if not out:
        raise ValueError("TXT 索引页里没有解析到任何分包链接")
    out.sort(key=lambda x: x["p"])
    return out


def parse_part_range(label: str) -> Optional[tuple[int, int]]:
    """``"捞尸人(1-500章).txt"`` → ``(1, 500)``；无范围信息 → ``None``。"""
    m = re.search(r"[（(]\s*(\d+)\s*[-~—]\s*(\d+)\s*章\s*[)）]", label)
    if not m:
        return None
    start, end = int(m.group(1)), int(m.group(2))
    if start <= 0 or end < start:
        return None
    return (start, end)


def resolve_book_id(value: Any, base_url: str = BASE_URL) -> str:
    """``"51"`` / ``51`` / ``"https://www.suduguu.com/51/"`` → ``"51"``。"""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("get-book 缺少 book_id")
    if raw.isdigit():
        return raw
    if "://" in raw:
        m = _ID_IN_URL_RE.search(urlsplit(raw).path)
        if m:
            return m.group(1)
    m = _ID_IN_URL_RE.search(raw)
    if m:
        return m.group(1)
    raise ValueError(f"无法从 {value!r} 解析出 book_id")


# --------------------------------------------------------------------------- #
# 模块
# --------------------------------------------------------------------------- #

@optional_bundle()
def _run_get_book(bundle: Bundle[Any] | None,
                  ctx: ModuleContext[_GetBookParams]) -> Bundle:
    params = ctx.params
    min_interval = float(params.get("min_interval") or DEFAULT_MIN_INTERVAL)
    jitter = float(params.get("jitter") or DEFAULT_JITTER)
    read_timeout = float(params.get("read_timeout") or DEFAULT_READ_TIMEOUT)

    # 站点域名候选（配置 / 缓存 / 默认）：params.base_url（覆盖表）只作为
    # 起点；命中的**终点 origin** 写进 bundle，供后续步骤直接复用。
    resolver = SiteResolver(ctx, min_interval=min_interval, jitter=jitter,
                            read_timeout=read_timeout)
    start = str(params.get("base_url") or "").rstrip("/")
    if start:
        resolver.adopt(start)

    book_id = resolve_book_id(params.get("book_id"), start or BASE_URL)
    ctx.log.info(f"读取书籍页：{book_id}")
    page = decode_bytes(resolver.page(f"/{book_id}/")[0])
    base = (resolver.base or start or BASE_URL).rstrip("/")
    book_url = f"{base}/{book_id}/"

    info = parse_book_page(page)
    toc = collect_toc(
        page, book_url,
        fetch_page=lambda u: decode_bytes(resolver.page_abs(u)[0]))
    ctx.log.info(f"《{info['title']}》{len(toc)} 章")

    parts = parse_txt_parts(
        decode_bytes(resolver.page(f"/{book_id}/txt.html")[0]), book_id)
    ctx.log.info(f"TXT 分包 {len(parts)} 个")

    data: dict[str, Any] = {
        "base_url": base,
        "book_id": book_id,
        "book_url": book_url,
    }
    data.update(info)
    data["toc"] = toc
    data["parts"] = parts
    return Bundle(data=data,
                  meta={"kind": BOOK_KIND, "n_chapters": len(toc),
                        "n_parts": len(parts)})


class _GetBookParams(TypedDict, total=False):
    book_id: Required[Any]
    base_url: str
    min_interval: float
    jitter: float
    read_timeout: float
    retry: dict[str, Any]


GET_BOOK = Module(
    manifest=ModuleManifest(
        id="get-book",
        name="抓书籍页",
        io={"builtin:update-request": BOOK_KIND},
        description="读取书籍页元数据 + 目录 + TXT 分包索引",
        params=_GetBookParams,
        user_params=["book_id", "base_url"],
        parallel=ParallelPolicy(mode="raw", exclusive=True),
        retry=RetryPolicy(max_times=4, delay=3.0),
    ),
    run=_run_get_book,
)


__all__ = ["GET_BOOK", "BOOK_KIND",
           "parse_book_page", "parse_toc", "parse_txt_parts",
           "parse_part_range", "resolve_book_id",
           "extract_next_toc_page", "collect_toc"]
