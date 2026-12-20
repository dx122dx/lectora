# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置 source：scan-html（列表页 → paths）。"""
from __future__ import annotations

import re
import threading
import time
import urllib.parse
from typing import Any, Optional, Required, TypedDict

from lectora.utils.text import strip_tags
from .. import bundle as B
from ..bundle import Bundle, BundleGroup
from ..context import ModuleContext
from ..module import Module, ModuleManifest
from ..policy import ParallelPolicy, RetryPolicy
from lectora.components.pipeline.executor import retry_call
from lectora.components.pipeline.guards import optional_as_group
from lectora.typecheck import FreeDict


class WikiCell(TypedDict):
    """wikitable 解析出的单元格（封闭键）。"""
    text: str
    href: str
    is_header: bool

_TABLE_RE = re.compile(
    r'<table[^>]*class="[^"]*wikitable[^"]*"[^>]*>(.*?)</table>',
    re.DOTALL | re.IGNORECASE)
_TABLE_FB_RE = re.compile(r"<table[^>]*>(.*?)</table>",
                          re.DOTALL | re.IGNORECASE)
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.DOTALL | re.IGNORECASE)
_CELL_RE = re.compile(r"<t([dh])[^>]*>(.*?)</t\1>", re.DOTALL | re.IGNORECASE)
_HREF_RE = re.compile(r'href="([^"]+)"')

class _HostThrottle:
    """按 host 的最小请求间隔。

    作用域是**进程**：同一站点的多个源共享节流，否则并发跑两个源等于把
    间隔翻倍。槽位在睡眠前先占住，避免同 host 的请求一起涌出。
    """

    def __init__(self) -> None:
        self._last: dict[str, float] = {}
        self._lock: threading.Lock = threading.Lock()

    def wait(self, host: str, min_interval: float) -> None:
        if min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            wait = min_interval - (now - self._last.get(host, 0.0))
            self._last[host] = now + max(wait, 0.0)
        if wait > 0:
            time.sleep(wait)


_THROTTLE = _HostThrottle()


def _encode_url(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(p.path, safe="/%:@&=+$,;~*'()!-._")
    return urllib.parse.urlunsplit(p._replace(path=path))


def _first_href(h: str) -> str:
    m = _HREF_RE.search(h)
    return m.group(1) if m else ""


def _throttle(host: str, min_interval: float) -> None:
    _THROTTLE.wait(host, min_interval)


def _fetch_page(url: str, ctx: ModuleContext, headers: dict[str, str],
                min_interval: float) -> str:
    host = urllib.parse.urlsplit(url).netloc.lower()

    def fetch_once() -> str:
        _throttle(host, min_interval)
        return ctx.http.get_text(_encode_url(url), timeout=30,
                                 headers=headers)

    return retry_call(
        ctx.retry, fetch_once,
        on_retry=lambda i, e, w: ctx.log.info(
            f"⚠ 请求失败（{e}），{w:.1f}s 后重试…"))


def _parse_wikitable(page: str, header_keys: list[tuple[str, str]]
                     ) -> list[FreeDict]:
    tm = _TABLE_RE.search(page) or _TABLE_FB_RE.search(page)
    if not tm:
        return []
    rows = _ROW_RE.findall(tm.group(1))
    parsed: list[list[WikiCell]] = []
    for row in rows:
        cells: list[WikiCell] = [
            {"text": strip_tags(c), "href": _first_href(c),
             "is_header": t.lower() == "h"}
            for t, c in _CELL_RE.findall(row)]
        if cells:
            parsed.append(cells)
    if not parsed:
        return []
    header = [c["text"] for c in parsed[0]]
    is_header = any(c["is_header"] for c in parsed[0])
    data = parsed[1:] if is_header else parsed
    mapping: dict[int, str] = {}
    for i, h in enumerate(header):
        for needle, key in header_keys:
            if needle and needle in h:
                mapping[i] = key
                break
    all_keys = [k for _, k in header_keys]
    out: list[FreeDict] = []
    for cells in data:
        rec: FreeDict = {k: "" for k in all_keys}
        rec["link"] = ""
        for i, c in enumerate(cells):
            k = mapping.get(i)
            if k:
                rec[k] = c["text"]
            if not rec["link"] and c["href"].startswith("/wiki/"):
                rec["link"] = c["href"]
        if rec.get("title") or rec.get("link"):
            out.append(rec)
    return out


def _try_select(page: str, selector: str) -> Optional[list[object]]:
    """尝试用 selectolax 或 bs4 做 CSS 选择；不可用则返回 None。"""
    try:
        from selectolax.parser import HTMLParser  # type: ignore
        return HTMLParser(page).css(selector)
    except ImportError:
        pass
    try:
        from bs4 import BeautifulSoup  # type: ignore
        return BeautifulSoup(page, "html.parser").select(selector)
    except ImportError:
        pass
    return None


def _extract_field(node: Any, rule: str) -> str:
    rule = (rule or "").strip()
    if not rule:
        return ""
    m = re.match(r"^(.*?)\s*@(\w+)$", rule)
    if m:
        sel, attr = m.group(1).strip(), m.group(2)
    else:
        sel, attr = rule, ""
    try:
        sub = (node.css_first(sel) if hasattr(node, "css_first")
               else node.select_one(sel)) if sel else node
    except Exception:
        sub = None
    if not sub:
        return ""
    if attr:
        try:
            return str(sub.attributes.get(attr, "")
                       if hasattr(sub, "attributes")
                       else sub.get(attr, ""))
        except Exception:
            return ""
    try:
        return (sub.text(strip=True) if hasattr(sub, "text")
                else sub.get_text(strip=True))
    except Exception:
        return ""


def _parse_css(page: str, row_selector: str,
               fields: dict[str, str]) -> list[FreeDict]:
    rows = _try_select(page, row_selector)
    if not rows:
        raise RuntimeError(f"row_selector 未命中：{row_selector}")
    out: list[FreeDict] = []
    for row in rows:
        rec = {k: _extract_field(row, v) for k, v in fields.items()}
        if not rec.get("title") and not rec.get("href"):
            continue
        if "href" in rec and "link" not in rec:
            rec["link"] = rec.pop("href")
        out.append(rec)
    return out


@optional_as_group()
def _run_scan_html(group: BundleGroup[Any] | None,
                   ctx: ModuleContext[_ScanHtmlParams]) -> BundleGroup:
    params = ctx.params
    url = str(params.get("url") or "")
    if not url:
        raise ValueError("scan-html 缺少 url")
    mode = str(params.get("mode") or "wikitable").lower()
    wiki_base = str(params.get("wiki_base") or "").rstrip("/")
    if not wiki_base:
        u = urllib.parse.urlsplit(url)
        wiki_base = f"{u.scheme}://{u.netloc}"
    headers = dict(params.get("headers") or {})
    min_interval = float(params.get("min_interval") or 0.0)
    header_keys_raw = params.get("header_keys") or []
    header_keys: list[tuple[str, str]] = []
    for item in header_keys_raw:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            header_keys.append((str(item[0]), str(item[1])))
        elif isinstance(item, dict):
            header_keys.append((str(item.get("match") or ""),
                                str(item.get("key") or "")))
    if not header_keys and mode == "wikitable":
        raise ValueError("wikitable 模式需要 header_keys 参数")
    ctx.log.info(f"拉取 {url}")
    page = _fetch_page(url, ctx, headers, min_interval)
    if mode == "css":
        items = _parse_css(page,
                           str(params.get("row_selector") or ""),
                           dict(params.get("fields") or {}))
    else:
        items = _parse_wikitable(page, header_keys)
    if not items:
        raise RuntimeError("未提取到任何条目")
    ctx.log.info(f"提取 {len(items)} 条链接")
    return BundleGroup(
        items=[Bundle(data=it, meta={"kind": B.BUILTIN_PATH}) for it in items],
        meta={"kind": B.BUILTIN_PATH, "wiki_base": wiki_base},
    )


class _ScanHtmlParams(TypedDict, total=False):
    url: Required[str]
    mode: str
    wiki_base: str
    headers: dict[str, str]
    min_interval: float
    row_selector: str
    fields: dict[str, str]
    header_keys: list[Any]
    retry: FreeDict


SCAN_HTML = Module(
    manifest=ModuleManifest(
        id="scan-html",
        name="扫描列表页",
        io={B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_PATH},
        description="抓取列表页，提取链接与元数据",
        params=_ScanHtmlParams,
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=4, delay=2.0),
    ),
    run=_run_scan_html,
)


__all__ = ["SCAN_HTML"]