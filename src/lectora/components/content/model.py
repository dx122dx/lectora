# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内容模型：章节、目录节点、占位符执行器协议。

``Chapter`` 是正文的统一表示（VFS / source / export 都产出它）；``Node`` 只
承载 ``VFS.list()`` 需要的摘要；``PlaceholderRunner`` 是 VFS 发现占位章节时
回调 pipeline 的协议。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from .frontmatter import parse_front_matter, strip_front_matter


@dataclass(slots=True)
class Chapter:
    """章节。

    两种构造方式：

    - VFS / source / export 从原始文本构造：
      ``Chapter.from_raw(rel, raw, is_volume=...)``
    - 手工构造（罕见）：直接给 ``meta`` / ``body`` / ``is_volume``
    """

    rel: str
    # 开放形态：见 :class:`~lectora.components.content.frontmatter.FrontMatter`（已知键契约，未知键保留）
    meta: dict[str, Any] = field(default_factory=dict)
    body: str = ""
    is_volume: bool = False

    raw: str = ""

    title: str = ""
    author: str = ""
    _parsed: bool = False

    @classmethod
    def from_raw(cls, rel: str, raw: str, *,
                 is_volume: bool = False) -> "Chapter":
        ch = cls(rel=rel, raw=raw, is_volume=is_volume)
        ch.parse()
        return ch

    def parse(self) -> "Chapter":
        """从 raw 解析 meta / body / title / author（幂等）。"""
        if self._parsed:
            return self
        if not self.raw:
            self._parsed = True
            return self
        self.meta = parse_front_matter(self.raw)
        self.body = strip_front_matter(self.raw)
        fallback = (self.rel.rsplit("/", 1)[-1] if self.rel else "根目录")
        self.title = str(self.meta.get("title") or fallback)
        self.author = str(self.meta.get("author") or "")
        self._parsed = True
        return self

    def to_raw(self) -> str:
        """还原为 markdown 文本。有 raw 时原样返回；否则从 meta + body 拼。"""
        if self.raw:
            return self.raw
        if not self.meta:
            return self.body
        import yaml
        fm = yaml.safe_dump(self.meta, allow_unicode=True, sort_keys=False,
                            default_flow_style=False).rstrip("\n")
        return f"---\n{fm}\n---\n\n{self.body}"

    @property
    def display_title(self) -> str:
        if self.title:
            return self.title
        fb = (self.rel.rsplit("/", 1)[-1] if self.rel else "根目录")
        return str(self.meta.get("title") or fb)

    @property
    def display_author(self) -> str:
        return self.author or str(self.meta.get("author") or "")


@dataclass(slots=True)
class Node:
    """``VFS.list()`` 返回的子节点元信息摘要。"""

    rel: str
    name: str
    title: str
    kind: str                    # "chapter" | "volume"
    # 开放形态：见 :class:`~lectora.components.content.frontmatter.FrontMatter`（已知键契约，未知键保留）
    meta: dict[str, Any] = field(default_factory=dict)
    n: int = 0                   # volume 的后代章节数


class PlaceholderRunner(Protocol):
    """VFS 检测到章节的 front matter 含 ``pipeline`` 字段时回调。"""

    def __call__(self, chapter: Chapter, work_dir: str) -> None: ...


__all__ = ["Chapter", "Node", "PlaceholderRunner"]
