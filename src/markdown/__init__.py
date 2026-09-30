# -*- coding: utf-8 -*-
"""统一 Markdown 层（``src/markdown``）：**一次解析、多路渲染**。

升级前是四套各自为政的实现（``resource/render.py`` 走 Python-Markdown +
正则改 HTML、``content/frontmatter.md_to_text`` 正则剥壳、``builtins/export.py``
的行级正则 + DOCX 原文照抄），本包把它们收成一条链：

    解析（markdown-it-py + 自写脚注/任务列表）
      → 节点树（nodes.Block / nodes.Inline，哑数据）
      → HTML / 纯文本（/ docx）三个渲染器

分层与依赖方向：

    parser / nodes     不认识 assets、URI、docx
    policy             图片与链接的解析策略（stream / offline / 透传），
                       经注入回调落到 AssetStore（鉴权仍在 SecurityManager）
    html / text / docx 只消费节点树

对外门面（其余都算内部实现）：

    parse(md_text)                  → list[Block]
    parse_safe(md_text)             → list[Block]（异常回退为单段纯文本）
    render_html(blocks, images=…, links=…)
    render_text(blocks) / render_with_notes(blocks)
"""
from __future__ import annotations

from typing import Any

from .html import render_html, sanitize_html
from .nodes import (BK, IK, Block, Inline, collect_images, iter_blocks,
                    iter_footnote_defs, iter_footnote_refs, iter_inlines,
                    number_footnotes)
from .parser import HTML_WHITELIST, create_parser, get_parser, parse
from .policy import (ImageResolver, LibraryLinks, LinkPolicy, PassthroughLinks,
                     null_link, offline_image, passthrough_image, stream_image)
from .text import render_text, render_with_notes

__all__ = [
    # 解析
    "parse", "parse_safe", "get_parser", "create_parser", "HTML_WHITELIST",
    # 节点
    "BK", "IK", "Block", "Inline", "iter_blocks", "iter_inlines",
    "collect_images", "iter_footnote_refs", "iter_footnote_defs",
    "number_footnotes",
    # 策略
    "ImageResolver", "LinkPolicy", "passthrough_image", "stream_image",
    "offline_image", "PassthroughLinks", "LibraryLinks", "null_link",
    # 渲染
    "render_html", "render_text", "render_with_notes", "render_docx",
    "sanitize_html",
]


def parse_safe(md_text: str) -> list[Block]:
    """解析；**异常不向上抛** —— 回退成「单个段落 = 原文」。

    整本导出时个别脏章节不该打断全流程（与升级前「渲染失败也不中断」一致）。
    """
    try:
        return parse(md_text)
    except Exception as e:  # noqa: BLE001 —— 解析器异常一律降级
        from ..core.console import get_logger
        get_logger("markdown").debug("解析失败，降级为纯文本：%s", e)
        body = str(md_text or "")
        return [Block(kind=BK.PARAGRAPH, inline=[Inline(IK.TEXT, text=body)],
                      extra={"hidden": False})]


def render_docx(*args: Any, **kwargs: Any):
    """docx 渲染入口（懒加载：只读网页路径不背 python-docx 的导入成本）。"""
    from .docx import render_docx as _impl
    return _impl(*args, **kwargs)
