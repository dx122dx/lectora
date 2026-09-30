# -*- coding: utf-8 -*-
"""Markdown → HTML 渲染 + 图片引用改写。

只做两件事：

    1. Markdown → HTML（``markdown`` 库）
    2. 把 ``<img src>`` 改写为浏览器可访问的 URL / 保留内联

**不做 scheme 判断**——所有 src → 本地 Path 的解析都在 ``AssetStore.local``。

两种模式：

    stream=True    网页渲染：把**内部** src（``get://assets/`` /
                   ``get://content/``）包装为 ``/api/internal?uri=<encoded>``；
                   其余原样。**不下载、不查缓存**——纯字符串处理。

    stream=False   离线渲染（导出）：调 ``store.local`` 同步解析：
                   命中 / 下载成功 → ``asset.as_file_url()``（``file://``）；
                   失败 → ``<span class="img-missing">`` 占位符。
                   ``data:`` 保留内联（不落盘），渲染器自行处理。
"""
from __future__ import annotations

import html
import re
import urllib.parse
from typing import TYPE_CHECKING, Optional

import markdown as _md

from ..content.frontmatter import strip_front_matter
from ..core.text import xml_safe
from .asset import AssetStore
from .uri import Parser

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from ..security import TokenLike

_IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+[^)]*)?\)")
_IMG_RE_LOOSE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)")


# =========================================================================== #
# stream：字符串包装
# =========================================================================== #

def _stream_url(src: str) -> str:
    """网页渲染：把**内部** src 包装为 ``/api/internal?uri=<encoded>``。

    内部 = ``origin_type ∈ {assets, content}``；
    其余（``data:`` / ``http(s):`` / ``mailto:`` / ``#anchor`` / 无 scheme
    / ...）一律原样，由浏览器处理——后端**不代理**，防 SSRF。
    """
    if not src:
        return src
    s = src.strip()
    if not s:
        return src
    parsed = Parser.parse(s)
    if parsed.origin_type in ("assets", "content"):
        return "/api/internal?uri=" + urllib.parse.quote(s, safe="")
    return src


def _rewrite_images_stream(html_text: str) -> str:
    """网页渲染：把 <img src> 包装为 /api/internal?uri=...（纯字符串）。"""
    def repl(m: re.Match) -> str:
        tag = m.group(0)
        sm = re.search(r'src="([^"]+)"', tag)
        if not sm:
            return tag
        src = html.unescape(sm.group(1))
        if not src.strip():
            return ""
        return tag.replace(sm.group(1), html.escape(_stream_url(src)))

    return re.sub(r"<img[^>]*>", repl, html_text)


# =========================================================================== #
# sync：Path → file:// URL 映射
# =========================================================================== #

def _placeholder(src: str) -> str:
    title = html.escape(f"图片不可用：{src}")
    return (f'<span class="img-missing" title="{title}">'
            f'🖼 图片加载失败</span>')


def _rewrite_images_sync(html_text: str, store: AssetStore,
                         token: "TokenLike | None" = None, *,
                         allow_download: bool = True) -> str:
    """离线渲染：调 ``store.local`` → ``Asset`` → ``file://`` 绝对 URL。

    - ``data:`` 保留内联（不经过 store）——WeasyPrint / EPUB 阅读器自行处理；
    - 命中 / 下载成功 → 输出 ``asset.as_file_url()``（``file://...``）；
    - 未命中 → ``<span class="img-missing">`` 占位符。

    导出场景不用于浏览器，``file://`` 由 weasyprint / EPUB 打包器直接读。
    """
    def repl(m: re.Match) -> str:
        tag = m.group(0)
        sm = re.search(r'src="([^"]+)"', tag)
        if not sm:
            return tag
        src = html.unescape(sm.group(1))
        if not src.strip():
            return ""
        # data URI: 保留内联
        if src.lstrip().startswith("data:"):
            return tag
        asset = store.local(src, token, allow_download=allow_download)
        if asset is None:
            return _placeholder(src)
        return tag.replace(sm.group(1),
                           html.escape(asset.as_file_url()))

    return re.sub(r"<img[^>]*>", repl, html_text)


# =========================================================================== #
# 对外接口
# =========================================================================== #

def render_markdown(md_text: str, store: Optional[AssetStore] = None,
                    token: "TokenLike | None" = None, md_path: str = "",
                    *, allow_download: bool = True,
                    stream: bool = False) -> str:
    """渲染 Markdown 为 HTML5。

    ``token`` 是**调用者身份**（``TokenLike | None``）：解析图片 URI 时按它
    鉴权（谁调用用谁的）。

    ``stream=False``（导出）：同步解析图片 → 命中给 URL，未命中占位符。
    ``stream=True``（网页）：只包装 <img src> 为 /api/internal，语义交给
                            server；渲染不被下载阻塞。

    正文先过 ``xml_safe``（XML 非法控制字符的唯一剔除点）：网页 / PDF /
    EPUB 三条路径共用本函数，规则不许分叉。
    """
    body = strip_front_matter(xml_safe(md_text))
    converter = _md.Markdown(extensions=["extra", "sane_lists"],
                             output_format="html")
    html_out = converter.convert(body)

    if stream:
        html_out = _rewrite_images_stream(html_out)
    elif store is not None:
        html_out = _rewrite_images_sync(html_out, store, token,
                                        allow_download=allow_download)
    return html_out


def split_image_line(line: str) -> tuple[str, list[tuple[str, str]]]:
    stripped = line.strip()
    if len(stripped) > 500:
        return stripped, []
    matches = list(_IMG_RE_LOOSE.finditer(stripped))
    if not matches:
        return stripped, []
    text = _IMG_RE_LOOSE.sub("", stripped).strip()
    imgs = [(m.group(1).strip(), m.group(2).strip()) for m in matches]
    return text, imgs


def extract_image_blocks(md_text: str) -> list[tuple[str, str, str]]:
    body = strip_front_matter(md_text)
    out: list[tuple[str, str, str]] = []
    for line in body.splitlines():
        stripped = line.strip()
        if len(stripped) > 500:
            continue
        ms = (list(_IMG_RE.finditer(stripped))
              or list(_IMG_RE_LOOSE.finditer(stripped)))
        for m in ms:
            out.append((m.group(1).strip(), m.group(2).strip(), stripped))
    return out


__all__ = [
    "render_markdown", "split_image_line", "extract_image_blocks",
]