# -*- coding: utf-8 -*-
"""视图层：在 VFS 之上做渲染、缓存、搜索、导航、展开。

本模块不做任何文件 IO；所有章节访问都经 ``self.vfs``。

VFS 与 Library 的分工：
    VFS      —— 章节存储、placeholder 执行、单层列表
    Library  —— 渲染 HTML、搜索、导航、collect

``Library`` **不是 ctx，也不持有身份**：它只是 content/ 的视图，环境由
core 层的 ``AppContext`` 提供；渲染时解析图片 URI 所需的身份由调用方以
``token`` 参数显式传入（谁调用就用谁的 token）。
"""
from __future__ import annotations

import os
import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import (TYPE_CHECKING, Any, Callable, Iterator, NotRequired,
                    Optional, TypedDict)

from ..core.config import AppConfig
from ..core.console import get_logger
from ..core.paths import is_hidden_name, norm_rel
from ..core.types import Node
from ..resource.asset import AssetStore
from ..resource.render import render_markdown
from ..resource.uri import is_anchor, is_external
from .frontmatter import md_to_text, natural_key, norm_tags
from .vfs import VFS

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from ..security import TokenLike

PluginResolver = Callable[[str], Optional[Any]]

_log = get_logger("data.library")


# =========================================================================== #
# 内容视图契约（TypedDict）
# =========================================================================== #
#
# 这些 view 直接序列化给 webview；它们在本仓内是「完全构造」的封闭键，适合作为
# 契约。除 ``Chapter``（见 :mod:`src.resource.types`）外，下列 TypedDict 用于
# 文档 + 边界 ``check_out`` 校验（见 :mod:`src.webview.server`）。内部函数返回
# 仍标 ``dict``（避免 typeguard 因提前返回的 ``{"error": ...}`` 等分支报错）。

class ChainLink(TypedDict, total=False):
    """``dir_chain`` 在 search 结果里的窄投影（仅 name / title）。"""
    name: str
    title: str


class ChainNode(TypedDict, total=False):
    """目录链单项。"""
    name: str
    title: str
    path: str
    is_volume: bool
    source: str


class RootNode(TypedDict, total=False):
    """根节点视图。"""
    kind: str
    name: str
    path: str
    title: str
    description: str
    source: str


class TreeNodeMeta(TypedDict, total=False):
    """章节 / 卷节点的 meta 投影（章 7 键，卷仅 tags）。"""
    author: str
    volume: str
    chapter: str
    tags: list[str]
    date: str
    zid: str
    aid: str


class TreeNode(TypedDict, total=False):
    """目录树节点。"""
    kind: str
    name: str
    path: str
    title: str
    description: str
    source: str
    n: int
    meta: TreeNodeMeta


class ChildrenView(TypedDict, total=False):
    """``/api/node`` / ``/api/children`` 响应。"""
    children: list[TreeNode]
    total: int


@dataclass
class ChildrenStream:
    """``?query=children&iter=1`` 的惰性产物（流式端点逐行写出）。

    ``total`` 是**全量**直接子条目数（廉价计数，不解析 front matter）；
    ``items`` 逐条产出与 :class:`ChildrenView` 元素同构的节点 dict。
    """
    total: int
    items: Iterator[dict]


@dataclass
class SearchStream:
    """``?query=search&iter=1`` 的惰性产物（``items`` 同 :class:`SearchHit`）。"""
    total: int
    items: Iterator[dict]


class TreeView(TypedDict, total=False):
    """``/api/tree`` 响应。"""
    root: RootNode
    children: list[TreeNode]
    total: int


class SearchHit(TypedDict, total=False):
    """``/api/search`` 单条命中。"""
    kind: str
    name: str
    path: str
    title: str
    meta: dict[str, Any]
    chain: list[ChainLink]


class SearchResult(TypedDict, total=False):
    """``/api/search`` 响应。"""
    items: list[SearchHit]
    total: int
    offset: int


class NavResult(TypedDict, total=False):
    """``Library.nav`` 返回。"""
    prev: Optional[str]
    next: Optional[str]
    index: int
    total: int


class CollectItem(TypedDict, total=False):
    """``Library.collect`` 单条。"""
    path: str
    src_target: Optional[str]


class TitleIndexEntry(TypedDict, total=False):
    """``_title_index`` 缓存项。"""
    title: str
    tags: list[str]


def md_to_html(md: str, store: Optional[AssetStore] = None,
               ctx=None, md_path: str = "") -> str:
    return render_markdown(md, store, ctx, md_path)


class Library:
    """content/ 的视图层。"""

    def __init__(self, config: AppConfig, *,
                 plugin_resolver: Optional[PluginResolver] = None,
                 placeholder_runner=None) -> None:
        self.config = config
        self.vfs: VFS = config.vfs
        self.content_dir: Path = self.vfs.root
        self.assets_dir: Path = config.paths.assets_dir
        self.asset_store = AssetStore(self.assets_dir)
        self._plugin_resolver = plugin_resolver
        if placeholder_runner is not None:
            self.vfs.set_runner(placeholder_runner)

        self._chapter_cache: dict[str, tuple] = {}
        self._title_index: Optional[dict[str, dict]] = None
        # 注意：Library **不持有 token**（身份是调用链级的，谁调用用谁的）。
        # 需要解析资源的方法（get_md 渲染图片 URI）都收 ``token`` 参数。

    # ------------------------------------------------------------------ #
    # 根节点 / 目录链
    # ------------------------------------------------------------------ #

    def root_node(self) -> dict:
        ch = self.vfs.read("", load=False)
        meta = ch.meta if ch else {}
        return {
            "kind": "dir", "name": "", "path": "",
            "title": str(meta.get("title") or "根目录"),
            "description": str(meta.get("description") or ""),
            "source": str(meta.get("source") or ""),
        }

    def dir_chain(self, rel: str) -> list[dict]:
        norm = norm_rel(rel)
        parts = norm.split("/") if norm else []
        chain: list[dict] = [self._chain_item("", "")]
        cur = ""
        for part in parts:
            cur = f"{cur}/{part}".strip("/")
            chain.append(self._chain_item(part, cur))
        return chain

    def _chain_item(self, name: str, rel: str) -> dict:
        ch = self.vfs.read(rel, load=False)
        meta = ch.meta if ch else {}
        title = str(meta.get("title") or (name or "根目录"))
        return {
            "name": name,
            "title": title,
            "path": rel,
            "is_volume": bool(ch.is_volume) if ch is not None else False,
            "source": str(meta.get("source") or ""),
        }

    def dir_title(self, rel: str) -> str:
        ch = self.vfs.read(rel, load=False)
        if ch is None:
            return rel.rsplit("/", 1)[-1] if rel else ""
        return ch.title

    # ------------------------------------------------------------------ #
    # 章节读取（含 HTML 渲染）
    # ------------------------------------------------------------------ #

    def get_md(self, rel: str, render_html: bool = True,
               *, token: "TokenLike | None" = None) -> Optional[dict]:
        """读取章节（可选渲染 HTML）。

        ``token`` = **本次调用的调用者身份**（``TokenLike | None``；渲染时
        解析图片 URI 按它鉴权）。
        """
        rel = rel.strip("/")

        ch = self.vfs.read(rel)
        if ch is None:
            return None

        if ch.meta.get("pipeline"):
            _log.debug("get_md rel=%s 仍带 pipeline 字段（异常）", rel)

        if render_html:
            # 失效机制：缓存键为 (mtime, out)。磁盘改动 → mtime 变 →
            # 旧对象自然失效，长跑进程（browse）不会返回旧章节。
            mt = self.vfs.mtime(rel)
            cached = self._chapter_cache.get(rel)
            if cached and cached[0] == mt:
                return cached[1]

        meta = dict(ch.meta)
        tags = norm_tags(meta.get("tags"))
        if not tags:
            parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
            pch = self.vfs.read(parent, load=False)
            if pch is not None:
                tags = norm_tags(pch.meta.get("tags"))
        meta["tags"] = tags

        out = {
            "path": rel,
            "name": rel.rsplit("/", 1)[-1] if "/" in rel else rel,
            "title": ch.title,
            "meta": meta,
            "body": ch.body,
            "chain": self.dir_chain(rel),
            "text": md_to_text(ch.body),
            "is_dir": ch.is_volume,
        }
        if render_html:
            html_out = render_markdown(ch.body, self.asset_store, token, rel,
                                       stream=True)
            out["html"] = self._rewrite_links(html_out, rel, meta)
            self._chapter_cache[rel] = (self.vfs.mtime(rel), out)
        return out

    # ------------------------------------------------------------------ #
    # 目录子条目（分页视图 / 惰性流）
    # ------------------------------------------------------------------ #

    def iter_children(self, rel: str = "", offset: int = 0,
                      limit: int = 0) -> ChildrenStream:
        """目录子条目的惰性流：``total`` 廉价计数 + 逐条投影的节点迭代器。

        ``limit=0`` 表示全量（流式端点用）；分页语义与 :meth:`children` 一致。
        """
        rel = str(rel or "").strip("/")
        return ChildrenStream(total=self.vfs.count_children(rel),
                              items=self._iter_nodes(rel, offset, limit))

    def _iter_nodes(self, rel: str, offset: int,
                    limit: int) -> Iterator[dict]:
        end = offset + limit if limit else None
        for i, n in enumerate(self.vfs.iter_scan(rel)):
            if i < offset:
                continue
            if end is not None and i >= end:
                return
            yield self._node_to_dict(n)

    def children(self, rel: str = "", offset: int = 0, limit: int = 250) -> dict:
        stream = self.iter_children(rel, offset, limit)
        return {"children": list(stream.items), "total": stream.total}

    def count_paths(self, rels: list[str]) -> dict[str, int]:
        """逐路径递归统计**章节数**（``rel=""`` 即整库）。

        入参里出现几个路径就返回几个键（含空串 = 根目录）；空列表 → 空 dict。
        """
        out: dict[str, int] = {}
        for rel in rels or []:
            rel = str(rel).strip("/")
            _, n = self.vfs.count(rel)
            out[rel] = n
        return out

    @staticmethod
    def _node_to_dict(n: Node) -> dict:
        meta = n.meta or {}
        if n.kind == "volume":
            return {
                "kind": "dir", "name": n.name, "path": n.rel,
                "title": n.title,
                "description": str(meta.get("description") or ""),
                "source": str(meta.get("source") or ""),
                "n": n.n,
                "meta": {"tags": norm_tags(meta.get("tags"))},
            }
        return {
            "kind": "md", "name": n.name, "path": n.rel,
            "title": n.title,
            "source": str(meta.get("source") or ""),
            "meta": {
                "author": meta.get("author", ""),
                "volume": meta.get("volume", ""),
                "chapter": meta.get("chapter", ""),
                "tags": norm_tags(meta.get("tags")),
                "date": meta.get("date", ""),
                "zid": meta.get("zid", ""),
                "aid": meta.get("aid", ""),
            },
        }

    # ------------------------------------------------------------------ #
    # 搜索
    # ------------------------------------------------------------------ #

    def iter_search(self, q: str, offset: int = 0,
                    limit: int = 0) -> SearchStream:
        """搜索命中的惰性流：``total`` 为命中总数，``items`` 逐条投影。

        首次调用会构建标题索引（之后走缓存）；``limit=0`` 表示全量。
        """
        q = (q or "").strip().lower()
        if not q:
            return SearchStream(total=0, items=iter(()))
        self._ensure_title_index()
        hits = [(p, info) for p, info in (self._title_index or {}).items()
                if q in info["title"].lower() or q in p.lower()]
        hits.sort(key=lambda x: natural_key(x[0]))
        return SearchStream(total=len(hits),
                            items=self._iter_hits(hits, offset, limit))

    def _iter_hits(self, hits: list[tuple], offset: int,
                   limit: int) -> Iterator[dict]:
        end = offset + limit if limit else None
        for i, (p, info) in enumerate(hits):
            if i < offset:
                continue
            if end is not None and i >= end:
                return
            yield self._hit_to_dict(p, info)

    def _hit_to_dict(self, p: str, info: dict) -> dict:
        tags = info.get("tags") or []
        if not isinstance(tags, list):
            tags = []
        return {
            "kind": "md",
            "name": p.rsplit("/", 1)[-1] if "/" in p else p,
            "path": p,
            "title": info["title"],
            "meta": {"tags": [t for t in tags if t]},
            "chain": [{"name": x.get("name", ""),
                       "title": x.get("title", "")}
                      for x in self.dir_chain(p)],
        }

    def search(self, q: str, offset: int = 0, limit: int = 100) -> dict:
        if not (q or "").strip():
            return {"items": [], "total": 0}
        stream = self.iter_search(q, offset, limit)
        return {"items": list(stream.items), "total": stream.total,
                "offset": offset}

    def _ensure_title_index(self) -> None:
        if self._title_index is not None:
            return
        from concurrent.futures import ThreadPoolExecutor

        rels: list[str] = []
        for root, dirs, fs in os.walk(self.content_dir):
            dirs[:] = [x for x in dirs if not is_hidden_name(x)]
            for fn in fs:
                if (is_hidden_name(fn) or fn == "_index.md"
                        or not fn.endswith(".md")):
                    continue
                p = Path(root) / fn
                rels.append(p.relative_to(self.content_dir)
                            .with_suffix("").as_posix())

        def read_one(rel: str) -> tuple:
            ch = self.vfs.read(rel, load=False)
            if ch is None:
                return rel, {"title": rel.rsplit("/", 1)[-1], "tags": []}
            return rel, {"title": ch.title,
                         "tags": norm_tags(ch.meta.get("tags"))}

        idx: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=16) as ex:
            for rel, info in ex.map(read_one, rels):
                idx[rel] = info
        _log.debug("title index built: %d entries", len(idx))
        self._title_index = idx

    # ------------------------------------------------------------------ #
    # 链接改写
    # ------------------------------------------------------------------ #

    def _rewrite_links(self, html_in: str, md_path: str,
                       meta: dict[str, object]) -> str:
        import html as _html

        wiki_base = str(meta.get("wiki_base")
                        or self.config.wiki_base).rstrip("/")
        wiki_path = str(meta.get("wiki_path") or "")
        has_wiki = bool(wiki_path)

        def repl(m):
            tag = m.group(0)
            hm = re.search(r'href="([^"]*)"', tag)
            if not hm:
                return tag
            raw = _html.unescape(hm.group(1)).strip()
            if not raw:
                return tag

            if is_anchor(raw):
                return tag

            if is_external(raw):
                if "target=" not in tag:
                    return tag[:-1] + ' target="_blank" rel="noopener">'
                return tag

            vfs = self._resolve_href(raw, md_path)
            if vfs:
                path, kind = vfs
                new_tag = re.sub(r'href="[^"]*"', 'href="#"', tag, count=1)
                return new_tag[:-1] + (
                    f' data-vfs-path="{_html.escape(path, quote=True)}"'
                    f' data-vfs-kind="{kind}">'
                )

            if not has_wiki:
                return tag
            url = (wiki_base + raw if raw.startswith("/")
                   else urllib.parse.urljoin(wiki_base + wiki_path, raw))
            new_tag = re.sub(r'href="[^"]*"',
                             'href="' + _html.escape(url, quote=True) + '"',
                             tag, count=1)
            if "target=" not in new_tag:
                new_tag = new_tag[:-1] + ' target="_blank" rel="noopener">'
            return new_tag

        return re.sub(r"<a\s[^>]*>", repl, html_in)

    def _resolve_href(self, href: str, md_path: str) -> Optional[tuple]:
        if is_anchor(href) or is_external(href):
            return None
        clean = href.split("#", 1)[0].split("?", 1)[0]
        if not clean:
            return None

        candidates: list[str] = []
        if clean.startswith("/"):
            r = clean.lstrip("/")
            candidates.append(r)
            if r.startswith("wiki/"):
                candidates.append(r[5:])
        else:
            md_dir = md_path.rsplit("/", 1)[0] if "/" in md_path else ""
            raw = f"{md_dir}/{clean}" if md_dir else clean
            parts: list[str] = []
            for p in raw.split("/"):
                if p in ("", "."):
                    continue
                if p == "..":
                    if parts:
                        parts.pop()
                    continue
                parts.append(p)
            candidates.append("/".join(parts))
            if md_path:
                candidates.append(f"{md_path}/{clean}")

        for c in candidates:
            try:
                c = urllib.parse.unquote(c)
            except Exception:
                pass
            c = c.strip("/")
            if c.endswith(".md"):
                c = c[:-3]
            if not c:
                continue
            ch = self.vfs.read(c, load=False)
            if ch is not None:
                _log.debug("href=%r md_path=%r → vfs=%r (%s)",
                           href, md_path, c,
                           "dir" if ch.is_volume else "md")
                return (c, "dir" if ch.is_volume else "md")
        return None

    # ------------------------------------------------------------------ #
    # 导航 / 展开
    # ------------------------------------------------------------------ #

    def nav(self, rel: str) -> dict:
        dir_path = rel.rsplit("/", 1)[0] if "/" in rel else ""
        nodes = self.vfs.list(dir_path, limit=0)
        chapters = [n.rel for n in nodes if n.kind == "chapter"]
        idx = next((i for i, p in enumerate(chapters) if p == rel), None)
        return {
            "prev": chapters[idx - 1] if idx and idx > 0 else None,
            "next": (chapters[idx + 1]
                     if idx is not None and idx < len(chapters) - 1 else None),
            "index": (idx + 1) if idx is not None else 0,
            "total": len(chapters),
        }

    def collect(self, targets: list[dict]) -> list[dict]:
        out: list[dict] = []
        seen: set = set()
        for t in targets:
            if not isinstance(t, dict):
                continue
            rel = str(t.get("path", "")).strip("/")
            kind = str(t.get("kind", "md"))
            if kind == "dir":
                d = self.content_dir / rel if rel else self.content_dir
                if not d.is_dir():
                    continue
                mds: list[str] = []
                for f in d.rglob("*.md"):
                    if f.name == "_index.md" or is_hidden_name(f.name):
                        continue
                    rp = f.relative_to(self.content_dir)
                    # 与 VFS 的"隐藏条目"口径一致：`.` 前缀 = 不展示、
                    # 不导出、不计入 —— 隐藏目录里的 md 也不导出。
                    if any(is_hidden_name(part)
                           for part in rp.parts[:-1]):
                        continue
                    mds.append(str(rp.with_suffix("")).replace("\\", "/"))
                mds.sort(key=natural_key)
                for p in mds:
                    if p not in seen:
                        seen.add(p)
                        out.append({"path": p, "src_target": rel})
            else:
                # 显式要求导出隐藏路径 → 与"不导出"口径一致，跳过
                if any(is_hidden_name(seg) for seg in rel.split("/")):
                    continue
                if self.vfs.read(rel, load=False) is None:
                    continue
                if rel not in seen:
                    seen.add(rel)
                    out.append({"path": rel, "src_target": None})
        return out