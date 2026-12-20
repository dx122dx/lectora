# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Markdown 链接的解析 / 判断 / 拼接。

只做**文本机械处理**，不含任何 URI / base / 归一化语义：

    find_urls(text)  →  生成器，yield Url 对象
    is_headless(url) →  无头判断（bool）
    join_urls(text, urls) → 把（改过的）Url 列表拼回文本

调用方负责所有策略：怎么改写 url、要不要过滤 `is_image`、怎么处理 `..`。

用法：
    urls = list(find_urls(text))
    for u in urls:
        if u.is_image and is_headless(u.url):
            u.url = "get://assets/..."
    text = join_urls(text, urls)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Iterator

__all__ = ["Url", "find_urls", "is_headless", "join_urls"]


# [text](url) / ![alt](url "title") / ![alt](url 'title')
# - text/alt 不含 ']'
# - url 不含空白和 ')'（markdown 里 ')' 需转义为 %29）
# - title 可选，含前导空白 + 单/双引号
_LINK_RE = re.compile(
    r'(?P<img>!?)\[(?P<text>[^\]]*)\]'
    r'\((?P<url>[^)\s]+)'
    r'(?P<title>\s+(?:"[^"]*"|\'[^\']*\'))?'
    r'\)'
)

# 形如 scheme:...（mailto: / data: / http: / ...）
_SCHEME_RE = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.\-]*:')


@dataclass
class Url:
    """一个 markdown 链接（图片或普通链接）。

    ``url`` 是**可变字段**；调用方在迭代中直接改它，再交给 ``join_urls``。
    """

    is_image: bool
    text: str
    url: str              # ← 遍历中改这个
    title: str            # 含前导空格与引号；无 title 时为 ""
    start: int            # 在原文中的起始偏移（含 '!'）
    end: int              # 结束偏移（不含）

    def render(self) -> str:
        """按当前字段拼回单条链接。"""
        bang = "!" if self.is_image else ""
        return f"{bang}[{self.text}]({self.url}{self.title})"


def find_urls(text: str) -> Iterator[Url]:
    """生成器：yield 文本中每一个 markdown 链接（含图片）。"""
    for m in _LINK_RE.finditer(text or ""):
        yield Url(
            is_image=bool(m.group("img")),
            text=m.group("text"),
            url=m.group("url"),
            title=m.group("title") or "",
            start=m.start(),
            end=m.end(),
        )


def is_headless(url: str) -> bool:
    """判断 ``url`` 是否为"无头"（需要 base 解析）。

    - 空 / 仅空白        → ``False``
    - ``//`` / ``#`` 开头 → ``False``
    - 带 scheme（``x:``） → ``False``
    - 其余（相对 / 绝对路径）→ ``True``

    本函数**只做判断**，不检查 ``..``、不决定怎么改写。
    """
    s = (url or "").strip()
    if not s:
        return False
    if s.startswith("//") or s.startswith("#"):
        return False
    if _SCHEME_RE.match(s):
        return False
    return True


def join_urls(text: str, urls: Iterable[Url]) -> str:
    """按 ``start`` / ``end`` 拼回文本；使用每个 Url **当前**的 ``url`` 值。

    - ``urls`` 可以乱序（内部会按 start 排序）；
    - ``span`` 必须互不重叠，否则抛 ``ValueError``。
    """
    items = sorted(urls, key=lambda u: u.start)
    parts: list[str] = []
    pos = 0
    for u in items:
        if u.start < pos:
            raise ValueError(
                f"join_urls: span 重叠 ({u.start}, {u.end}) vs pos={pos}")
        parts.append(text[pos:u.start])
        parts.append(u.render())
        pos = u.end
    parts.append(text[pos:])
    return "".join(parts)