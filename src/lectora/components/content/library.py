# -*- coding: utf-8 -*-
"""视图层：在 VFS 之上做渲染、缓存、搜索、导航、展开。

本模块不做任何文件 IO；所有章节访问都经 ``self.vfs``。

VFS 与 Library 的分工：
    VFS      —— 章节存储、placeholder 执行、单层列表
    Library  —— 渲染 HTML、搜索、导航、collect

``Library`` **不持有调用者身份**：它只是 content/ 的视图，目录与 URI 注册表
在构造时注入；渲染时解析图片 URI 所需的身份由调用方以 ``token`` 参数显式传入
（谁调用就用谁的 token）。
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import (TYPE_CHECKING, Any, Callable, Iterator, NotRequired,
                    Optional, TypedDict, cast)

from lectora.core import session
from lectora.core.session import Component
from lectora.components.config import AppConfig
from lectora.components.config.component import ConfigComponent
from lectora.components.module.registry import ModulesComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.resource.uri import UriRegistryComponent
from lectora.components.security import SecurityComponent
from lectora.components.task.manager import TaskComponent
from lectora.utils.console import get_logger
from lectora.utils.paths import is_hidden_name, norm_rel
from lectora.components.resource.permissions import PLACEHOLDER_PERMISSIONS
from lectora.components.security import acquire_token
from .model import Node, PlaceholderRunner
from lectora.lib.markdown import (Block, LibraryLinks, parse_safe, render_html,
                        render_with_notes, stream_image)
from lectora.components.resource.asset import AssetStore
from lectora.components.resource.types import CollectedItem, ExportTarget
from lectora.components.resource.uri import UriRegistry
from lectora.typecheck import FreeDict
from .frontmatter import natural_key, norm_tags
from .vfs import VFS

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from lectora.core.session import Session
    from lectora.components.security import TokenLike

#: 占位符执行器工厂：入参是 Library 自己的 VFS（执行结果要写回同一个 VFS）。
PlaceholderFactory = Callable[[VFS], PlaceholderRunner]

_log = get_logger("data.library")

# 标题索引的磁盘缓存：与图片缓存同处 assets/cache（都是可重建的派生物）
_INDEX_CACHE_NAME = "content-index.json"
_INDEX_CACHE_VERSION = 1


def _title_matches(q: str, rel: str, info: TitleIndexEntry) -> bool:
    """标题或路径命中（``q`` 已小写）。"""
    return q in info["title"].lower() or q in rel.lower()


def _cache_row(row: object) -> Optional[tuple[str, int, int, TitleIndexEntry]]:
    """缓存行 → ``(rel, mtime_ns, size, 索引项)``；形态不符 → None（丢弃该行）。"""
    if not isinstance(row, list) or len(row) != 5:
        return None
    rel, mtime_ns, size, title, tags = row
    if (not isinstance(rel, str) or not isinstance(title, str)
            or not isinstance(tags, list)
            or not isinstance(mtime_ns, int) or not isinstance(size, int)):
        return None
    return rel, mtime_ns, size, {
        "title": title, "tags": [str(t) for t in tags]}


# =========================================================================== #
# 内容视图契约（TypedDict）
# =========================================================================== #
#
# 这些 view 直接序列化给 webview；它们在本仓内是「完全构造」的封闭键，适合作为
# 契约。除 ``Chapter``（见 :mod:`lectora.components.resource.types`）外，下列 TypedDict 用于
# 文档 + 边界 ``check_out`` 校验（见 :mod:`lectora.webview.server`）。内部函数返回
# 仍标 ``dict``（避免 typeguard 因提前返回的 ``{"error": ...}`` 等分支报错）。

class ChainLink(TypedDict):
    """``dir_chain`` 在 search 结果里的窄投影（仅 name / title）。"""
    name: str
    title: str


class ChainNode(TypedDict):
    """目录链单项。"""
    name: str
    title: str
    path: str
    is_volume: bool
    source: str


class RootNode(TypedDict):
    """根节点视图。"""
    kind: str
    name: str
    path: str
    title: str
    description: str
    source: str


class TreeNodeMeta(TypedDict):
    """章节 / 卷节点的 meta 投影：可展示字段 + 其余字段。

    ``extra`` 是 front matter 里除可展示字段外的整块内容，原样透传；
    视图层不解析、不枚举其中的键。
    """
    author: str
    date: NotRequired[datetime | date]
    tags: list[str]
    extra: FreeDict


class TreeNode(TypedDict):
    """目录树节点。"""
    kind: str
    name: str
    path: str
    title: str
    source: str
    meta: TreeNodeMeta
    description: NotRequired[str]       # 仅卷节点
    n: NotRequired[int]                 # 仅卷节点


class ChildrenView(TypedDict):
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
    items: Iterator[TreeNode]


@dataclass
class SearchStream:
    """``?query=search&iter=1`` 的惰性产物（``items`` 同 :class:`SearchHit`）。

    ``total`` 为 ``None`` 表示**边扫边出、总数未定**（冷启动时索引还在建）：
    此时 ``count`` 是已扫到的命中数，流走完即命中总数。
    """
    total: Optional[int]
    items: Iterator[SearchHit]
    count: int = 0


class SearchHit(TypedDict):
    """``/api/search`` 单条命中。"""
    kind: str
    name: str
    path: str
    title: str
    # 开放形态：章节 front matter，已知键见 FrontMatter，未知键保留
    meta: dict[str, Any]
    chain: list[ChainLink]


class SearchResult(TypedDict):
    """``/api/search`` 响应。"""
    items: list[SearchHit]
    total: int
    offset: NotRequired[int]


class NavResult(TypedDict):
    """``Library.nav`` 返回。"""
    prev: Optional[str]
    next: Optional[str]
    index: int
    total: int


class TitleIndexEntry(TypedDict):
    """``_title_index`` 缓存项。"""
    title: str
    tags: list[str]


class Library:
    """content/ 的视图层。"""

    def __init__(self, config: AppConfig, *,
                 uri_registry: UriRegistry,
                 placeholder_factory: Optional[PlaceholderFactory] = None) -> None:
        self.vfs: VFS = VFS(config.snapshot.content)
        self.content_dir: Path = self.vfs.root
        self.assets_dir: Path = config.snapshot.assets
        # registry 由装配方传入：Library 不再靠全局 Session 反查自己的依赖
        self.asset_store: AssetStore = AssetStore(self.assets_dir,
                                                  registry=uri_registry)
        if placeholder_factory is not None:
            # 工厂拿得到 VFS：占位符执行要往同一个 VFS 写回章节
            self.vfs.set_runner(placeholder_factory(self.vfs))

        self._chapter_cache: dict[str, tuple[float, FreeDict]] = {}
        self._title_index: Optional[dict[str, TitleIndexEntry]] = None
        self._index_lock: threading.Lock = threading.Lock()
        # 注意：Library **不持有 token**（身份是调用链级的，谁调用用谁的）。
        # 需要解析资源的方法（get_md 渲染图片 URI）都收 ``token`` 参数。

    def close(self, *, timeout: float = 1.0) -> None:
        """释放 Library 名下的运行期资源（常驻下载线程）。"""
        self.asset_store.close(timeout=timeout)

    # ------------------------------------------------------------------ #
    # 根节点 / 目录链
    # ------------------------------------------------------------------ #

    def root_node(self) -> RootNode:
        ch = self.vfs.read("", load=False)
        meta = ch.meta if ch else {}
        return {
            "kind": "dir", "name": "", "path": "",
            "title": str(meta.get("title") or "根目录"),
            "description": str(meta.get("description") or ""),
            "source": str(meta.get("source") or ""),
        }

    def dir_chain(self, rel: str) -> list[ChainNode]:
        norm = norm_rel(rel)
        parts = norm.split("/") if norm else []
        chain: list[ChainNode] = [self._chain_item("", "")]
        cur = ""
        for part in parts:
            cur = f"{cur}/{part}".strip("/")
            chain.append(self._chain_item(part, cur))
        return chain

    def _chain_item(self, name: str, rel: str) -> ChainNode:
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
               *, token: "TokenLike | None" = None) -> Optional[FreeDict]:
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

        # 一次解析、两路消费：text 与 html 读同一棵节点树，语义不会分叉
        # （html 只在需要时渲染：``render_html=False`` 的调用方不为它买单）。
        blocks = parse_safe(ch.body)
        out = {
            "path": rel,
            "name": rel.rsplit("/", 1)[-1] if "/" in rel else rel,
            "title": ch.title,
            "meta": meta,
            "body": ch.body,
            "chain": self.dir_chain(rel),
            "text": render_with_notes(blocks),
            "is_dir": ch.is_volume,
        }
        if render_html:
            out["html"] = self._html_from(blocks, rel, meta)
            self._chapter_cache[rel] = (self.vfs.mtime(rel), out)
        return out

    def _html_from(self, blocks: list[Block], rel: str, meta: FreeDict) -> str:
        """节点树 → 网页 HTML。

        图片走 stream 策略（内部 src → ``/api/internal``，不下载、不阻塞首屏）；
        链接走站内 / wiki 策略（渲染期直接产出属性，不再对 HTML 做正则后处理）。
        """
        links = LibraryLinks(
            self.vfs, rel,
            wiki_base=str(meta.get("wiki_base") or ""),
            wiki_path=str(meta.get("wiki_path") or ""),
        )
        return render_html(blocks, images=stream_image, links=links)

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
                    limit: int) -> Iterator[TreeNode]:
        end = offset + limit if limit else None
        for i, n in enumerate(self.vfs.iter_scan(rel)):
            if i < offset:
                continue
            if end is not None and i >= end:
                return
            yield self._node_to_dict(n)

    def children(self, rel: str = "", offset: int = 0,
                 limit: int = 250) -> FreeDict:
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
    def _node_to_dict(n: Node) -> TreeNode:
        meta = n.meta or {}
        extra = meta.get("extra")
        meta_view: TreeNodeMeta = {
            "author": str(meta.get("author") or ""),
            "tags": norm_tags(meta.get("tags")),
            "extra": cast(FreeDict, extra) if isinstance(extra, dict) else {},
        }
        if meta.get("date") is not None:      # YAML 日期保持原生类型
            meta_view["date"] = meta["date"]
        if n.kind == "volume":
            return {
                "kind": "dir", "name": n.name, "path": n.rel,
                "title": n.title,
                "description": str(meta.get("description") or ""),
                "source": str(meta.get("source") or ""),
                "n": n.n,
                "meta": meta_view,
            }
        return {
            "kind": "md", "name": n.name, "path": n.rel,
            "title": n.title,
            "source": str(meta.get("source") or ""),
            "meta": meta_view,
        }

    # ------------------------------------------------------------------ #
    # 搜索
    # ------------------------------------------------------------------ #

    def iter_search(self, q: str, offset: int = 0,
                    limit: int = 0) -> SearchStream:
        """搜索命中的惰性流：``items`` 逐条投影，``total`` 见 :class:`SearchStream`。

        **不等索引建完**：冷启动时边扫边出（第一条命中不必等整库读完），扫完
        顺手把索引与磁盘缓存落下；之后的搜索走内存索引。``limit=0`` 表示全量。
        """
        q = (q or "").strip().lower()
        if not q:
            return SearchStream(total=0, items=iter(()))
        stream = SearchStream(total=None, items=iter(()))
        stream.items = self._iter_page(stream, q, offset, limit)
        return stream

    def _iter_page(self, stream: SearchStream, q: str, offset: int,
                   limit: int) -> Iterator[SearchHit]:
        end = offset + limit if limit else None
        dirs: dict[str, list[ChainLink]] = {}
        for i, (rel, info) in enumerate(self._iter_matches(q)):
            stream.count = i + 1
            if i < offset:
                continue
            # 越过页尾仍继续数（不产出）：count 因此恒等于命中总数，
            # 分页流也能报出准确 total
            if end is not None and i >= end:
                continue
            yield self._hit_to_dict(rel, info, dirs)

    def _iter_matches(self, q: str) -> Iterator[tuple[str, TitleIndexEntry]]:
        """按树序产出命中的 ``(rel, 索引项)``。

        有内存索引 → 直接过滤（1.4 万条子串匹配，毫秒级）；没有（冷启动）→
        边扫边建边吐，扫完落到 ``_title_index`` 与磁盘缓存。
        """
        index = self._title_index
        if index is not None:
            for rel, info in index.items():
                if _title_matches(q, rel, info):
                    yield rel, info
            return
        built: dict[str, TitleIndexEntry] = {}
        for rel, info in self._iter_index_entries():
            built[rel] = info
            if _title_matches(q, rel, info):
                yield rel, info
        # 并发冷启动可能扫了两遍：谁先完成谁留下（内容同源）
        with self._index_lock:
            if self._title_index is None:
                self._title_index = built

    def _hit_to_dict(
            self, p: str, info: TitleIndexEntry,
            dirs: Optional[dict[str, list[ChainLink]]] = None
    ) -> SearchHit:
        tags = info["tags"]
        leaf = p.rsplit("/", 1)[-1] if "/" in p else p
        parent = p.rsplit("/", 1)[0] if "/" in p else ""
        if dirs is None:
            dirs = {}
        prefix = dirs.get(parent)
        if prefix is None:
            # 同一目录下的命中共享祖先链：整条链只解析一次（同目录几千条命中
            # 不必把根 _index.md 读几千遍），叶子用索引里已有的标题。
            prefix = [ChainLink(name=x["name"], title=x["title"])
                      for x in self.dir_chain(parent)]
            dirs[parent] = prefix
        return {
            "kind": "md",
            "name": leaf,
            "path": p,
            "title": info["title"],
            "meta": {"tags": [t for t in tags if t]},
            "chain": [*prefix, ChainLink(name=leaf, title=info["title"])],
        }

    def search(self, q: str, offset: int = 0, limit: int = 100) -> FreeDict:
        """分页搜索视图（要知道确切 ``total``，所以先把命中扫完再切片）。"""
        q = (q or "").strip().lower()
        if not q:
            return {"items": [], "total": 0}
        hits = list(self._iter_matches(q))
        end = offset + limit if limit else None
        dirs: dict[str, list[ChainLink]] = {}
        return {
            "items": [self._hit_to_dict(rel, info, dirs)
                      for rel, info in hits[offset:end]],
            "total": len(hits),
            "offset": offset,
        }

    # ------------------------------------------------------------------ #
    # 标题索引：只读 front matter + 磁盘缓存做增量校验
    # ------------------------------------------------------------------ #

    def _cache_path(self) -> Path:
        """索引缓存落点：``assets/cache/`` 与图片缓存同级（可重建的派生物）。"""
        return self.assets_dir / "cache" / _INDEX_CACHE_NAME

    def _index_entry(self, rel: str) -> TitleIndexEntry:
        meta = self.vfs.read_meta(rel)
        return {
            "title": str(meta.get("title") or rel.rsplit("/", 1)[-1]),
            "tags": norm_tags(meta.get("tags")),
        }

    def _iter_index_entries(self) -> Iterator[tuple[str, TitleIndexEntry]]:
        """按树序产出 ``(rel, 索引项)``，并把校验过的快照写回磁盘缓存。

        只对 ``mtime_ns`` / ``size`` 变了的文件读 front matter（前 8KB），
        其余直接复用缓存 —— 加一章只重读一章，不是重读整库。
        """
        cached = self._load_cache()
        rows: list[tuple[str, int, int, TitleIndexEntry]] = []
        stale = False
        completed = False
        try:
            for rel, mtime_ns, size in self.vfs.iter_md_entries():
                hit = cached.get(rel)
                if hit is not None and hit[0] == mtime_ns and hit[1] == size:
                    info = hit[2]
                else:
                    info = self._index_entry(rel)
                    stale = True
                rows.append((rel, mtime_ns, size, info))
                yield rel, info
            completed = True
        finally:
            # 缓存是**逐文件备忘录**（键为 rel，值带 mtime/size 校验），不是
            # 整库快照 —— 因此半份也有效：客户端中途断开时把已读到的部分落下，
            # 下次只补剩下的那截。全量走完且条目集变了（文件被删）才需要剪枝。
            if stale or (completed and len(cached) != len(rows)):
                self._write_cache(rows)

    def _load_cache(self) -> dict[str, tuple[int, int, TitleIndexEntry]]:
        try:
            raw = json.loads(self._cache_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        if raw.get("version") != _INDEX_CACHE_VERSION:
            return {}
        files = raw.get("files")
        if not isinstance(files, list):
            return {}
        out: dict[str, tuple[int, int, TitleIndexEntry]] = {}
        for row in files:
            parsed = _cache_row(row)
            if parsed is not None:
                rel, mtime_ns, size, info = parsed
                out[rel] = (mtime_ns, size, info)
        return out

    def _write_cache(
            self, rows: list[tuple[str, int, int, TitleIndexEntry]]) -> None:
        path = self._cache_path()
        payload = {
            "version": _INDEX_CACHE_VERSION,
            "files": [[rel, mtime_ns, size, info["title"], info["tags"]]
                      for rel, mtime_ns, size, info in rows],
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, path)
        except OSError as e:
            _log.debug("标题索引缓存写入失败: %s", e)

    # ------------------------------------------------------------------ #
    # 导航 / 展开
    # ------------------------------------------------------------------ #

    def nav(self, rel: str) -> FreeDict:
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

    def collect(self, targets: list[ExportTarget]) -> list[CollectedItem]:
        out: list[CollectedItem] = []
        seen: set[str] = set()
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


# --------------------------------------------------------------------------- #
# Session 组件
# --------------------------------------------------------------------------- #


@session.marks.component("library")
@acquire_token(PLACEHOLDER_PERMISSIONS)
@session.marks.dependencies(
    ConfigComponent, TaskComponent, UriRegistryComponent, PathsComponent,
    ModulesComponent, SecurityComponent)
class LibraryComponent(Component[Library]):
    """内容库（``session.get[LibraryComponent]()``）：VFS / AssetStore / 占位符执行器。

    ``token`` 由注册器按 :data:`PLACEHOLDER_PERMISSIONS` 派生后注入 —— 它是
    占位符流水线的装配输入，不是身份入口（身份是调用链级的）。
    """

    def __init__(self, session: "Session", params: FreeDict, *,
                 token: "TokenLike | None" = None) -> None:
        from functools import partial

        from lectora.components.pipeline.placeholder import run_placeholder

        self.session: "Session" = session
        self._legacy_warned: bool = False
        config = session.get[ConfigComponent]()
        tasks = session.get[TaskComponent]()
        uri_registry = session.get[UriRegistryComponent]()
        paths = session.get[PathsComponent]()
        modules = session.get[ModulesComponent]()
        self.value: Library = Library(
            config,
            placeholder_factory=lambda vfs: partial(
                run_placeholder, vfs=vfs, tasks=tasks,
                registry=uri_registry,
                data_dir=paths.data_dir,
                lock_dir=paths.lock_dir,
                modules=modules, token=token),
            uri_registry=uri_registry,
        )
        # AssetStore 不在组件表里，绑定由创建点负责（进度窗口要用 TaskComponent）
        self.value.asset_store.bind(session)
        self._warn_legacy_exports()

    def _warn_legacy_exports(self) -> None:
        """旧导出目录提醒（每个 Session 只报一次）。"""
        if self._legacy_warned:
            return
        self._legacy_warned = True
        paths = self.session.get[PathsComponent]()
        legacy = paths.project_root / "exports"
        if legacy.is_dir():
            get_logger("core.session").info(
                "检测到旧导出目录 %s；已改用 %s，可手动删除旧目录",
                legacy, paths.tasks_dir / "product")

    def cleanup(self) -> None:
        self.value.close()