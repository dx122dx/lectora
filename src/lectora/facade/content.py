# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内容域：章节、目录、搜索、计数、导航。

对应 ``get://content/...`` 与 ``library://content/...``。视图与章节同类型
（``is_dir`` 区分），所以目录也用 :meth:`read` 读。
"""
from __future__ import annotations

from typing import cast

from lectora.components.content.library import (ChildrenStream, ChildrenView, NavResult,
                               SearchResult, SearchStream)
from lectora.components.resource.types import Chapter
from .base import Domain, content_path
from .errors import FacadeNotFound


class ContentDomain(Domain):
    """只读内容面。写章节属于 core 写入管道，不经 Facade。"""

    # ------------------------------------------------------------------ #
    # 章节
    # ------------------------------------------------------------------ #

    def read(self, rel: str = "", *, raw: bool = False) -> Chapter:
        """读一个节点（章节或目录，看 ``is_dir``）。

        ``raw=True``：不渲染 HTML / 纯文本，也不触发占位符展开 —— 给需要原始
        markdown 的调用方（CLI 读、导出目标枚举）用。
        """
        params = {"raw": "1"} if raw else {}
        return cast(Chapter, self._call(
            f"get://content/{content_path(rel)}", **params))

    def root(self, *, raw: bool = False) -> Chapter:
        """库根节点（``read("")`` 的等价写法）。"""
        return self.read("", raw=raw)

    def exists(self, rel: str = "") -> bool:
        """节点是否存在（只区分 not_found，其余失败照常抛）。"""
        try:
            self.read(rel, raw=True)
        except FacadeNotFound:
            return False
        return True

    # ------------------------------------------------------------------ #
    # 目录
    # ------------------------------------------------------------------ #

    def children(self, rel: str = "", *, offset: int = 0,
                 limit: int = 250) -> ChildrenView:
        """直接子条目（分页视图）。"""
        return cast(ChildrenView, self._call(
            f"library://content/{content_path(rel)}",
            query="children", offset=offset, limit=limit))

    def iter_children(self, rel: str = "", *, offset: int = 0,
                      limit: int = 0) -> ChildrenStream:
        """直接子条目的惰性流（``limit=0`` = 全量）。"""
        return cast(ChildrenStream, self._call(
            f"library://content/{content_path(rel)}",
            query="children", iter="1", offset=offset, limit=limit))

    def search(self, q: str, *, offset: int = 0,
               limit: int = 100) -> SearchResult:
        """按标题 / 标签搜索（分页视图）。"""
        return cast(SearchResult, self._call(
            "library://content/", query="search", q=q,
            offset=offset, limit=limit))

    def iter_search(self, q: str, *, offset: int = 0,
                    limit: int = 0) -> SearchStream:
        """搜索结果惰性流（``limit=0`` = 全量）。"""
        return cast(SearchStream, self._call(
            "library://content/", query="search", iter="1", q=q,
            offset=offset, limit=limit))

    # ------------------------------------------------------------------ #
    # 计数 / 导航
    # ------------------------------------------------------------------ #

    def count(self, rel: str = "") -> int:
        """该节点下的章节数（``rel=""`` = 整库）。"""
        rel = content_path(rel)
        data = self._call(
            f"library://content/{rel}", query="count")
        counts = data.get("counts") if isinstance(data, dict) else None
        return int((counts or {}).get(rel, 0))

    def counts(self, rels: list[str]) -> dict[str, int]:
        """多条路径的章节数（逐条走 ``query=count``）。"""
        return {content_path(r): self.count(r) for r in rels}

    def nav(self, rel: str) -> NavResult:
        """同目录内上一章 / 下一章。"""
        return cast(NavResult, self._call(
            f"library://content/{content_path(rel)}", query="nav"))


__all__ = ["ContentDomain"]
