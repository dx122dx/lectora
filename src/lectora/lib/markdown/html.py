# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""HTML 渲染器：节点树 → HTML5 片段（网页 / PDF / EPUB 共用）。

契约（**只加不删**，调用方与 CSS 不必改）：

稳定的表示（CSS / 前端依赖这些类名与属性）：

- 图片缺失 → ``<span class="img-missing" title="图片不可用：src">🖼 图片加载失败</span>``
- 站内链接 → ``<a href="#" data-vfs-path="…" data-vfs-kind="md|dir">``
- 外链 → 原 href + ``target="_blank" rel="noopener"``
- 段落 / 标题 / 列表 / 引用 / 表格沿用既有标签形态

结构化输出：

- 图片 → ``<figure><img …>[<figcaption>alt</figcaption>]</figure>``
  （有替代文字才出图题；缺图同样包在 ``<figure>`` 里，沿用 ``img-missing`` 类名）
- 脚注区 ``<section class="footnotes">`` + 引用 ``<sup class="fn-ref">``
- 任务列表 ``<li class="task-list-item"><input type="checkbox" …>``
- 代码块 ``class="language-xxx"``（与 Python-Markdown 的 fenced_code 一致）

原始 HTML **不直通**：只有 ``parser.HTML_WHITELIST`` 里的标签保留（属性只留
``class``），其余转义成文本。
"""
from __future__ import annotations

import html as _html
import re
from typing import Callable, Iterator, Optional

from lectora.utils.text import xml_safe
from .nodes import BK, IK, Block, Inline
from .parser import HTML_WHITELIST
from .policy import ImageResolver, LinkPolicy, passthrough_image

__all__ = ["render_html", "sanitize_html"]

_TAG_RE = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]*)([^>]*?)/?>")
_ATTR_CLASS_RE = re.compile(r"""class\s*=\s*("([^"]*)"|'([^']*)')""")


# =========================================================================== #
# 原始 HTML：白名单过滤
# =========================================================================== #

def sanitize_html(raw: str, tags: frozenset[str] = HTML_WHITELIST) -> str:
    """白名单过滤：白名单标签保留（属性只留 class），其余整体转义为文本。"""
    text = str(raw or "")
    out: list[str] = []
    pos = 0
    for m in _TAG_RE.finditer(text):
        out.append(_esc(text[pos:m.start()]))
        name = m.group(1).lower()
        if name in tags:
            attrs = ""
            cm = _ATTR_CLASS_RE.search(m.group(2) or "")
            if cm:
                attrs = f' class="{_esc_attr(cm.group(2) or cm.group(3) or "")}"'
            out.append(f"</{name}>" if m.group(0).startswith("</")
                       else f"<{name}{attrs}>")
        else:
            out.append(_esc(m.group(0)))
        pos = m.end()
    out.append(_esc(text[pos:]))
    return "".join(out)


# =========================================================================== #
# 渲染
# =========================================================================== #

class _CallableLinks:
    """把裸函数 ``(href, text) -> (href, attrs)`` 适配成 ``LinkPolicy``。"""

    def __init__(
            self,
            fn: Callable[[str, str], tuple[str, dict[str, str]]],
    ) -> None:
        self._fn: Callable[[str, str], tuple[str, dict[str, str]]] = fn

    def rewrite(self, href: str, text: str = "") -> tuple[str, dict[str, str]]:
        return self._fn(href, text)


class _Ctx:
    def __init__(self, images: ImageResolver, links: Optional[LinkPolicy],
                 tags: frozenset[str]) -> None:
        self.images: ImageResolver = images
        if links is not None and not hasattr(links, "rewrite"):
            links = _CallableLinks(links) if callable(links) else None
        self.links: Optional[LinkPolicy] = links
        self.tags: frozenset[str] = tags

    # ---- 块 ---- #
    def blocks(self, blocks: list[Block]) -> str:
        out: list[str] = []
        for b in blocks:
            html_out = self.block(b)
            if html_out:
                out.append(html_out)
        return "".join(out)

    def block(self, b: Block) -> str:
        kind = b.kind
        if kind == BK.PARAGRAPH:
            inner = self.inlines(b.inline)
            if not inner:
                return ""
            if b.extra.get("hidden"):
                return inner
            if _image_only(b.inline):
                # figure 是块级元素：包在 <p> 里会被 HTML 解析器拆开并补出
                # 空段落（图片独占一段是本项目语料的常态）→ 直接块级输出。
                return inner + "\n"
            return f"<p>{inner}</p>\n"
        if kind == BK.HEADING:
            level = min(max(int(b.level or 1), 1), 6)
            return f"<h{level}>{self.inlines(b.inline)}</h{level}>\n"
        if kind == BK.LIST:
            return self.list_html(b)
        if kind == BK.QUOTE:
            return f"<blockquote>\n{self.blocks(b.items)}</blockquote>\n"
        if kind == BK.TABLE:
            return self.table_html(b)
        if kind == BK.CODE:
            cls = (f' class="language-{_esc_attr(b.info)}"' if b.info else "")
            return f"<pre><code{cls}>{_esc(b.text)}</code></pre>\n"
        if kind == BK.HR:
            return "<hr>\n"
        if kind == BK.HTML:
            return self.html_block(b.text)
        if kind == BK.FOOTNOTE:
            return ""                      # 定义只在文末脚注区渲染
        if kind == BK.ITEM:                # 兜底：孤立 item
            return self.blocks(b.items)
        return ""

    def list_html(self, b: Block) -> str:
        tag = "ol" if b.ordered else "ul"
        start = (f' start="{int(b.start)}"'
                 if b.ordered and int(b.start or 1) != 1 else "")
        out = [f"<{tag}{start}>\n"]
        for item in b.items:
            out.append(self.item_html(item))
        out.append(f"</{tag}>\n")
        return "".join(out)

    def item_html(self, item: Block) -> str:
        inner: list[str] = []
        if item.extra.get("task"):
            checked = " checked" if item.extra.get("checked") else ""
            inner.append('<input class="task-list-item-checkbox" '
                         f'type="checkbox" disabled{checked}> ')
        cls = ' class="task-list-item"' if item.extra.get("task") else ""
        # 紧凑列表：段落不包 <p>（与 markdown-it / Python-Markdown 一致）
        body = self.blocks(item.items)
        return f"<li{cls}>{''.join(inner)}{body.rstrip()}</li>\n"

    def table_html(self, b: Block) -> str:
        align = list(b.extra.get("align") or [])
        head = list(b.extra.get("head") or [])
        rows = list(b.extra.get("rows") or [])
        out = ["<table>\n"]
        for row in head:
            out.append("<thead>\n<tr>\n")
            for idx, cell in enumerate(row):
                out.append(f"<th{_align_attr(align, idx)}>"
                           f"{self.inlines(cell)}</th>\n")
            out.append("</tr>\n</thead>\n")
        if rows:
            out.append("<tbody>\n")
            for row in rows:
                out.append("<tr>\n")
                for idx, cell in enumerate(row):
                    out.append(f"<td{_align_attr(align, idx)}>"
                               f"{self.inlines(cell)}</td>\n")
                out.append("</tr>\n")
            out.append("</tbody>\n")
        out.append("</table>\n")
        return "".join(out)

    def html_block(self, raw: str) -> str:
        safe = sanitize_html(raw, self.tags)
        if "<" not in safe or safe == _esc(raw):
            # 全是转义后的文本 → 当段落处理（保留换行语义）
            body = safe.strip()
            if not body:
                return ""
            return f"<p>{body}</p>\n"
        return safe if safe.endswith("\n") else safe + "\n"

    # ---- 行内 ---- #
    def inlines(self, nodes: list[Inline]) -> str:
        return "".join(self.inline(n) for n in nodes or ())

    def inline(self, n: Inline) -> str:
        kind = n.kind
        if kind == IK.TEXT:
            return _esc(n.text)
        if kind == IK.STRONG:
            return f"<strong>{self.inlines(n.children)}</strong>"
        if kind == IK.EM:
            return f"<em>{self.inlines(n.children)}</em>"
        if kind == IK.DEL:
            return f"<del>{self.inlines(n.children)}</del>"
        if kind == IK.CODE:
            return f"<code>{_esc(n.text)}</code>"
        if kind == IK.LINK:
            return self.link_html(n)
        if kind == IK.IMAGE:
            return self.image_html(n)
        if kind == IK.FOOTNOTE_REF:
            return self.footnote_ref_html(n)
        if kind == IK.SOFTBREAK:
            return "\n"
        if kind == IK.HARDBREAK:
            return "<br>\n"
        if kind == IK.HTML:
            return sanitize_html(n.text, self.tags)
        return _esc(n.text)

    def link_html(self, n: Inline) -> str:
        href, attrs = (self.links.rewrite(n.href, _plain_text(n.children))
                       if self.links is not None else (n.href, {}))
        title = n.title
        extra = "".join(f' {k}="{_esc_attr(v)}"' for k, v in attrs.items())
        t = f' title="{_esc_attr(title)}"' if title else ""
        return (f'<a href="{_esc_attr(href)}"{t}{extra}>'
                f'{self.inlines(n.children)}</a>')

    def image_html(self, n: Inline) -> str:
        url = self.images(n.href, n.text)
        if url == "":
            return ""
        if url is None:
            # 缺失图片的占位（CSS / 前端依赖 img-missing）
            title = _esc_attr(f"图片不可用：{n.href}")
            return (f'<figure><span class="img-missing" title="{title}">'
                    f'🖼 图片加载失败</span></figure>')
        alt = f' alt="{_esc_attr(n.text)}"' if n.text else ""
        title = f' title="{_esc_attr(n.title)}"' if n.title else ""
        caption = f"<figcaption>{_esc(n.text)}</figcaption>" if n.text else ""
        return (f'<figure><img src="{_esc_attr(url)}"{alt}{title}>'
                f'{caption}</figure>')

    def footnote_ref_html(self, n: Inline) -> str:
        idx = int(n.extra.get("index") or 0)
        label = str(n.extra.get("label") or n.text or "")
        if idx <= 0:
            return _esc(f"[^{label}]")
        return (f'<sup class="fn-ref" id="fnref-{idx}">'
                f'<a href="#fn-{idx}">[{idx}]</a></sup>')

    # ---- 脚注区 ---- #
    def footnotes_html(self, blocks: list[Block]) -> str:
        defs = [(int(b.extra.get("index") or 0), b) for b in _iter_blocks(blocks)
                if b.kind == BK.FOOTNOTE]
        items = sorted((i, b) for i, b in defs if i > 0)
        if not items:
            return ""
        out = ['<section class="footnotes">\n<hr>\n<ol>\n']
        for idx, b in items:
            body = self.blocks(b.items)
            back = (f'<a href="#fnref-{idx}" class="fn-back">↩</a>')
            body = _append_backlink(body, back)
            out.append(f'<li id="fn-{idx}" class="footnote">{body}</li>\n')
        out.append("</ol>\n</section>\n")
        return "".join(out)


def _image_only(nodes: list[Inline]) -> bool:
    """整段只有图片（含换行）—— 用来避免 ``<p><figure>`` 被解析器拆开。"""
    has_image = False
    for n in nodes or ():
        if n.kind == IK.IMAGE:
            has_image = True
            continue
        if n.kind in (IK.SOFTBREAK, IK.HARDBREAK):
            continue
        return False
    return has_image


def _append_backlink(body: str, back: str) -> str:
    """把「返回」链接塞进定义的最后一段（没有段落就补一个）。"""
    body = body.rstrip("\n")
    if body.endswith("</p>"):
        return body[:-len("</p>")] + " " + back + "</p>"
    return f"<p>{back}</p>" if not body else f"{body}\n<p>{back}</p>"


def _iter_blocks(blocks: Optional[list[Block]]) -> Iterator[Block]:
    for b in blocks or ():
        yield b
        if b.items:
            yield from _iter_blocks(b.items)


def _plain_text(nodes: list[Inline]) -> str:
    return "".join(n.text if n.kind in (IK.TEXT, IK.CODE) else _plain_text(n.children)
                   for n in nodes or ())


def _align_attr(align: list[str], idx: int) -> str:
    if idx < len(align) and align[idx]:
        return f' style="text-align:{align[idx]}"'
    return ""


def _esc(text: str) -> str:
    # 转义前先剔 XML 非法控制字符：PDF / EPUB 的 HTML 会进 HTML 解析器，
    # 带进去就是「All strings must be XML compatible」硬错误（与 docx 同一规则）。
    return _html.escape(xml_safe(text or ""), quote=False)


def _esc_attr(text: str) -> str:
    return _html.escape(xml_safe(text or ""), quote=True)


# =========================================================================== #
# 对外入口
# =========================================================================== #

def render_html(blocks: list[Block], *,
                images: ImageResolver = passthrough_image,
                links: Optional[LinkPolicy] = None,
                tags: frozenset[str] = HTML_WHITELIST) -> str:
    """节点树 → HTML 片段（网页 / PDF / EPUB 共用）。"""
    ctx = _Ctx(images, links, tags)
    body = ctx.blocks(blocks)
    notes = ctx.footnotes_html(blocks)
    return body + notes
