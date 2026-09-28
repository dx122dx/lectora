# -*- coding: utf-8 -*-
"""跨模块文本工具：HTML 纯文本抽取、相对链接解析（审计 B7/B10）。

此前 ``_strip_tags`` 在 scan / transform / fetch 各写一份（前两份逐字相同），
``_cp_resolve_url`` 与 ``_scrap_resolve_url`` 近乎逐字相同 —— 此处是唯一实现。
"""
from __future__ import annotations

import html
import re
import urllib.parse

_TAG_RE = re.compile(r"<[^>]+>")


def strip_tags(s: str) -> str:
    """去 HTML 标签 + ``&nbsp;`` 归一 + 实体反转义（粗提取纯文本）。"""
    out = _TAG_RE.sub("", str(s or ""))
    out = out.replace("&nbsp;", " ").replace("\u00a0", " ")
    return html.unescape(out).strip()


def resolve_url(link: str, base: str = "") -> str:
    """相对链接 → 绝对 URL。

    - 空链接 → ``""``（不把站点根当内容抓）
    - 已有 scheme 或 ``//`` → 原样
    - 以 ``/`` 开头 → 站点根 ``base`` + link
    - 其余 → ``urljoin(base + "/", link)``
    """
    link = str(link or "")
    if not link:
        return ""
    if link.startswith(("http://", "https://", "//")):
        return link
    base = str(base or "").rstrip("/")
    if link.startswith("/"):
        return base + link
    return urllib.parse.urljoin(base + "/", link)


__all__ = ["resolve_url", "strip_tags"]
