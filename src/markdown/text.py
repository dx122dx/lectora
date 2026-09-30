# -*- coding: utf-8 -*-
"""纯文本渲染器：节点树 → 可读纯文本（TXT 导出、``Library.get_md()["text"]``）。

与旧的 ``frontmatter.md_to_text``（正则剥壳，保留给「TXT (Legacy)」格式）相比，
这里走**同一份节点树**，因此表格、脚注、任务列表都能给出结构化的纯文本，
而不是原文照抄：

- 标题 → 文字 + 空行（与旧行为一致，不保留 ``#``）
- 列表 → ``- `` / ``1. `` 前缀（旧行为是**剥掉**标记，新 TXT 保留层级信息）
- 引用 → 每行前缀 ``> ``（旧行为剥掉）
- 软换行 → 原样保留（与旧 TXT 一样逐行输出）
- 表格 → 行内单元格以 ``\\t`` 分隔（旧行为是字面 ``| a | b |``）
- 代码块 → 每行缩进 4 空格
- 图片 → ``[图片：alt]``（无 alt 时 ``[图片]``）
- 链接 → 只保留文字
- 脚注 → 正文 ``[n]``，文末「注」列表
"""
from __future__ import annotations

from ..core.console import get_logger
from .nodes import BK, IK, Block, Inline

_log = get_logger("markdown.text")

__all__ = ["render_text", "render_with_notes"]

_INDENT = "    "


def render_text(blocks: list[Block]) -> str:
    """节点树 → 纯文本（结尾保证恰好一个换行）。"""
    parts: list[str] = []
    _blocks(blocks, parts, indent="")
    _log.debug("render_text 输入 %d 块", len(blocks or []))
    text = "\n".join(parts)
    text = text.rstrip("\n")
    return text + "\n" if text else ""


# =========================================================================== #
# 块
# =========================================================================== #

def _blocks(blocks: list[Block], parts: list[str], *, indent: str) -> None:
    for b in blocks:
        _block(b, parts, indent=indent)


def _block(b: Block, parts: list[str], *, indent: str) -> None:
    kind = b.kind
    if kind == BK.PARAGRAPH:
        text = _inlines(b.inline)
        if text.strip():
            _push_para(parts, indent + text)
        return
    if kind == BK.HEADING:
        text = _inlines(b.inline).strip()
        if text:
            _push_para(parts, indent + text)
        return
    if kind == BK.LIST:
        _list(b, parts, indent=indent)
        return
    if kind == BK.QUOTE:
        inner: list[str] = []
        _blocks(b.items, inner, indent="")
        body = [ln for ln in "\n".join(inner).splitlines() if ln.strip()]
        for ln in body:
            parts.append(f"{indent}> {ln}")
        parts.append("")
        return
    if kind == BK.TABLE:
        for row in list(b.extra.get("head") or []):
            parts.append(indent + "\t".join(_inlines(c) for c in row))
        for row in list(b.extra.get("rows") or []):
            parts.append(indent + "\t".join(_inlines(c) for c in row))
        parts.append("")
        return
    if kind == BK.CODE:
        for ln in (b.text or "").rstrip("\n").splitlines():
            parts.append(indent + _INDENT + ln if ln else "")
        parts.append("")
        return
    if kind == BK.HR:
        parts.append(indent + "-" * 8)
        parts.append("")
        return
    if kind == BK.HTML:
        return                       # 原始 HTML 不进纯文本
    if kind == BK.FOOTNOTE:
        return                       # 定义统一在文末「注」区输出


def _list(b: Block, parts: list[str], *, indent: str) -> None:
    for idx, item in enumerate(b.items):
        marker = f"{int(b.start) + idx}. " if b.ordered else "- "
        if item.extra.get("task"):
            marker = "- [x] " if item.extra.get("checked") else "- [ ] "
        item_parts: list[str] = []
        _blocks(item.items, item_parts, indent="")
        body = [ln for ln in "\n".join(item_parts).splitlines() if ln.strip()]
        if not body:
            continue
        parts.append(indent + marker + body[0])
        for ln in body[1:]:
            parts.append(indent + " " * len(marker) + ln)
    parts.append("")


def _push_para(parts: list[str], text: str) -> None:
    parts.append(text)
    parts.append("")


# =========================================================================== #
# 行内
# =========================================================================== #

def _inlines(nodes: list[Inline]) -> str:
    return "".join(_inline(n) for n in nodes or ())


def _inline(n: Inline) -> str:
    kind = n.kind
    if kind == IK.TEXT:
        return n.text
    if kind == IK.CODE:
        return n.text
    if kind == IK.STRONG or kind == IK.EM or kind == IK.DEL:
        return _inlines(n.children)
    if kind == IK.LINK:
        return _inlines(n.children) or n.href
    if kind == IK.IMAGE:
        return f"[图片：{n.text}]" if n.text else "[图片]"
    if kind == IK.FOOTNOTE_REF:
        idx = int(n.extra.get("index") or 0)
        return f"[{idx}]" if idx > 0 else f"[^{n.extra.get('label') or ''}]"
    if kind == IK.SOFTBREAK:
        return "\n"          # 保留软换行（旧 TXT 同样逐行保留，诗歌/引用更易读）
    if kind == IK.HARDBREAK:
        return "\n"
    if kind == IK.HTML:
        return ""
    return n.text


def render_with_notes(blocks: list[Block]) -> str:
    """正文 + 文末脚注列表（``render_text`` 的内部形态，供 TXT 导出使用）。"""
    body = render_text(blocks).rstrip("\n")
    notes = [(int(b.extra.get("index") or 0), b) for b in _iter(blocks)
             if b.kind == BK.FOOTNOTE and int(b.extra.get("index") or 0) > 0]
    if not notes:
        return body + "\n" if body else ""
    lines = ["", "注："]
    for idx, block in sorted(notes):
        inner: list[str] = []
        _blocks(block.items, inner, indent="")
        text = " ".join(ln.strip() for ln in "\n".join(inner).splitlines()
                        if ln.strip())
        lines.append(f"  [{idx}] {text}")
    return body + "\n".join(lines) + "\n"


def _iter(blocks: list[Block]):
    for b in blocks or ():
        yield b
        if b.items:
            yield from _iter(b.items)
