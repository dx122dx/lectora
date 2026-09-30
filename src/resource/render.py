# -*- coding: utf-8 -*-
"""[deprecated] Markdown → HTML 渲染：统一 md 层的薄包装。

正文渲染已迁到 ``src.markdown``（一次解析、多路渲染）：图片与链接的语义由
渲染期的策略回调决定，不再「先渲染成 HTML 再正则改回去」。本模块保留三个
公开名只为兼容既有调用方：

    render_markdown         → ``markdown.parse_safe`` + ``markdown.render_html``
    split_image_line        → 行级「文本 + 图片」拆分（docx 路径与图片预热仍在
                              使用；新代码请用 ``markdown.collect_images``）
    extract_image_blocks    → 全仓已无调用方，仅为兼容外部保留

新代码请直接 ``from ..markdown import ...``。
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Optional

from ..content.frontmatter import strip_front_matter
from .asset import AssetStore

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from ..security import TokenLike

_IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+[^)]*)?\)")
_IMG_RE_LOOSE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)")


# =========================================================================== #
# 对外接口
# =========================================================================== #

def render_markdown(md_text: str, store: Optional[AssetStore] = None,
                    token: "TokenLike | None" = None, md_path: str = "",
                    *, allow_download: bool = True,
                    stream: bool = False) -> str:
    """[deprecated] Markdown → HTML5 片段；转调统一 md 层。

    参数语义与升级前一致（``md_path`` 旧实现同样未使用，保留仅为签名兼容）：

    - ``stream=True``：图片只把**内部** src（assets / content）包装成
      ``/api/internal?uri=``，其余原样；不下载、不阻塞；
    - ``stream=False`` 且给了 ``store``：同步解析 → ``file://``，未命中给
      ``img-missing`` 占位，``data:`` 保留内联；
    - 两者都没有：图片原样输出。

    控制字符清洗、原始 HTML 白名单、站内 / 外链改写都在新层的渲染期完成。
    """
    from ..markdown import (offline_image, parse_safe, render_html,
                            stream_image)

    images = (stream_image if stream
              else offline_image(store, token, allow_download=allow_download))
    return render_html(parse_safe(md_text), images=images)


def split_image_line(line: str) -> tuple[str, list[tuple[str, str]]]:
    """[deprecated] 把一行拆成「去图片后的文本 + [(alt, src)]」。

    行级启发式（超过 500 字符的行直接放弃）；图片收集的新写法是
    ``markdown.collect_images``（与渲染同源，不会出现预热与渲染不一致）。
    """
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
    """[deprecated] 扫出全文的 ``(alt, src, 所在行)``；已无调用方。

    新写法：``markdown.parse_safe`` + ``markdown.collect_images``。
    """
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
