# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""章节渲染产物里的内部资源：抽出 URI 列表，并按调用者身份预热下载队列。"""
from __future__ import annotations

import html as html_lib
import re
from typing import Optional
from urllib.parse import unquote

from lectora.components.content.library import Library
from lectora.components.security import TokenLike

# 渲染后的 HTML 里，图片 src 形如：
#   src="/api/internal?uri=assets%3A%2F%2F..."
_INTERNAL_URI_RE = re.compile(r'src="/api/internal\?uri=([^"]+)"')


def _warm_internal_uris(lib: Optional[Library], token: Optional[TokenLike],
                        uris: list[str]) -> None:
    """把内部 URI 展开成 http URL 后提交下载队列（预热）。

    用**本次请求的调用者 token**：``url-bases://assets/`` 的展开也要过
    鉴权（谁调用就用谁的）。
    """
    if lib is None:
        return
    http_urls: list[str] = []
    for u in uris:
        http_urls.extend(lib.asset_store.expand(u, token))
    if http_urls:
        lib.asset_store.submit(http_urls)


def _collect_internal_uris(html: str) -> list[str]:
    """从渲染后的 HTML 里抽出所有 /api/internal?uri=... 的目标 URI。

    - 一层 html.unescape（src 属性被 escape 过）
    - 一层 unquote（``_stream_url`` 里 quote 过）
    """
    out: list[str] = []
    for raw in _INTERNAL_URI_RE.findall(html or ""):
        try:
            out.append(unquote(html_lib.unescape(raw)))
        except Exception:
            continue
    return out
