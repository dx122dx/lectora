# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""链接分类（唯一真相）：锚点 / 浏览器特殊协议 / 可外开 URL。

渲染期（链接改写、图片预热）与抓取期都要判同一件事，判定分叉会让同一条
``href`` 在两条路径上得到不同处置。
"""
from __future__ import annotations

# 锚点 / 页面内跳转 / 浏览器特殊协议（非 URL，不参与 SSRF 判定）
_ANCHOR_PREFIXES = ("#", "mailto:", "javascript:", "tel:", "data:")


def is_anchor(href: str) -> bool:
    """锚点 / 浏览器特殊协议（``#`` / ``mailto:`` / ``data:`` / ...）。"""
    return bool(href) and href.startswith(_ANCHOR_PREFIXES)


def is_external(href: str) -> bool:
    """可交给浏览器打开的 URL（``http://`` / ``https://`` / ``//``）。"""
    low = (href or "").lower()
    return low.startswith(("http://", "https://", "//"))


__all__ = ["is_anchor", "is_external"]
