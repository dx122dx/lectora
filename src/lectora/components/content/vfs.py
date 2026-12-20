# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""虚拟章节库：content/ 的唯一访问入口。

对外 5 个接口：
    read(rel) / update(rel, data, *, force) / exist(rel) / delete(rel) / list(rel)

抽象约定：
    - rel 不带 .md 后缀；
    - 一个 rel 对应一个节点，可能是章节（{rel}.md）或卷（{rel}/_index.md）；
    - "创建目录" = "创建 type=volume 的 chapter"；
    - read(rel) 对「目录存在但缺 {rel}/_index.md」返回**合成**的空卷节点（标题取
      目录名、不落盘）；exist(rel) 仍只认物理节点 —— 读得到 ≠ 已落盘，写侧判据
      不能被改宽，否则 _index.md 永远不会被补写（见 VFS._virtual_dir）；
    - read() 检测到 front matter 含 ``pipeline`` 时，自动调注入的 runner
      执行；执行成功后把旧 front matter 的业务字段（author / tags 等）
      合并进新章节、丢弃 pipeline / pipeline_params，并**写回磁盘**，
      使占位符正式"升级"为普通章节（后续 read 不再触发 runner）。
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Generator, Iterator, Optional

from lectora.typecheck import FreeDict
from lectora.utils.console import get_logger
from lectora.utils.paths import (has_dotdot, is_contained, is_hidden_name,
                               norm_rel)
from .frontmatter import (natural_key as _natural_key, parse_front_matter,
                          strip_front_matter)
from .model import Chapter, Node, PlaceholderRunner

_log = get_logger("content.vfs")

def _norm(rel: str) -> str:
    """rel 归一（唯一实现在 ``lectora.utils.paths.norm_rel``；此处补 ``.md`` 语义）。"""
    return norm_rel(rel, strip_md=True)


# 合并时丢弃的字段：保留会再次触发 runner
_PIPELINE_KEYS = ("pipeline", "pipeline_params")


def _merge_placeholder_meta(new_ch: Chapter, old_meta: FreeDict,
                            old_body: str) -> bool:
    """把旧占位符 front matter 的业务字段并入新章节。

    - 丢弃 pipeline / pipeline_params；
    - 其它字段：新章节里缺失（None / "" / []）才用旧值补；
    - 新 body 为空时沿用旧 body。

    返回 True 表示 new_ch 被修改（调用方应写回磁盘）。
    """
    changed = False
    for k, v in old_meta.items():
        if k in _PIPELINE_KEYS:
            continue
        cur = new_ch.meta.get(k)
        if cur in (None, "", []):
            new_ch.meta[k] = v
            changed = True
    if not (new_ch.body or "").strip() and (old_body or "").strip():
        new_ch.body = old_body
        changed = True
    return changed


UpdateData = Chapter | FreeDict | str


def _scan_dir(d: Path) -> Iterator[tuple[Path, str, bool, int, int]]:
    """按节点名自然序产出目录项 ``(path, 节点名, 是否目录, mtime_ns, size)``。

    过滤口径与 :meth:`VFS._candidates` 一致（隐藏条目 / ``_index.md`` 不列），
    但**不构造 Node**：只要 stat，供标题索引做增量校验。
    """
    try:
        entries = [e for e in os.scandir(d)
                   if not is_hidden_name(e.name) and e.name != "_index.md"]
    except OSError:
        return
    entries.sort(key=lambda e: _natural_key(e.name))
    for e in entries:
        try:
            st = e.stat()
            is_dir = e.is_dir()
        except OSError:
            continue
        yield Path(e.path), e.name, is_dir, st.st_mtime_ns, st.st_size


class VFS:
    """content/ 的章节级读写。对外 5 个方法 + 装配辅助。"""

    def __init__(self, root: str | Path, *,
                 runner: Optional[PlaceholderRunner] = None) -> None:
        self._root: Path = Path(root).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._runner: Optional[PlaceholderRunner] = runner
        self._list_cache: dict[str, tuple[tuple[int, ...], list[Node]]] = {}
        self._ph_lock: threading.Lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # 装配层辅助
    # ------------------------------------------------------------------ #

    @property
    def root(self) -> Path:
        return self._root

    def set_runner(self, runner: Optional[PlaceholderRunner]) -> None:
        self._runner = runner

    def rel_of(self, p: Path) -> Optional[str]:
        try:
            return p.resolve().relative_to(self._root).as_posix()
        except (ValueError, OSError):
            return None

    def invalidate(self, rel: str = "") -> None:
        if not rel:
            self._list_cache.clear()
            return
        rel = _norm(rel)
        self._list_cache.pop(rel, None)
        parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
        self._list_cache.pop(parent, None)

    def mtime(self, rel: str) -> int:
        """节点物理文件的 mtime_ns；不存在返回 0。供上层做缓存失效。"""
        rel = _norm(rel)
        candidates = []
        if rel:
            candidates.append(f"{rel}.md")
        candidates.append(self._index_phys(rel))
        for phys in candidates:
            p = self._abs(phys)
            if p and p.is_file():
                try:
                    return p.stat().st_mtime_ns
                except OSError:
                    return 0
        return 0

    def read_meta(self, rel: str) -> FreeDict:
        """只读 front matter（前 8KB），不解析正文。

        与 :meth:`read` 的差别只在**读多少**：章节页要正文，索引 / 列表只要
        front matter。标题索引靠它把「整库 200MB」降成「每个文件 8KB」。
        """
        rel = _norm(rel)
        for phys in (f"{rel}.md" if rel else "", self._index_phys(rel)):
            p = self._abs(phys) if phys else None
            if p is not None and p.is_file():
                return self._read_meta_path(p)
        return {}

    def iter_md_entries(self) -> Iterator[tuple[str, int, int]]:
        """按树序产出章节 ``(rel, mtime_ns, size)``，**不打开任何文件**。

        顺序与 :meth:`iter_scan` 同源：每层按节点名自然序，卷就地递归
        （混排）。不打开文件是刻意的 —— 标题索引拿它做增量校验，未变的
        文件不必再读 front matter。
        """
        stack: list[tuple[str, Iterator[tuple[Path, str, bool, int, int]]]] = [
            ("", _scan_dir(self._root))]
        while stack:
            rel, it = stack[-1]
            for p, name, is_dir, mt_ns, size in it:
                child = f"{rel}/{name}".strip("/")
                if is_dir:
                    stack.append((child, _scan_dir(p)))
                    break
                if name.lower().endswith(".md"):
                    yield child[:-3], mt_ns, size
            else:
                stack.pop()

    # ------------------------------------------------------------------ #
    # 对外 5 接口
    # ------------------------------------------------------------------ #

    def exist(self, rel: str) -> bool:
        rel = _norm(rel)
        if rel and self._is_file(f"{rel}.md"):
            return True
        return self._is_file(self._index_phys(rel))

    def read(self, rel: str, *, load: bool = True) -> Optional[Chapter]:
        rel = _norm(rel)
        ch = self._read_raw(rel)
        if ch is None or not load:
            return ch

        # 无 runner 或不是占位符 → 直接返回
        if self._runner is None or not ch.meta.get("pipeline"):
            return ch

        _log.debug("vfs.read 触发占位符 rel=%s", rel)

        # 占位符 → 同一 VFS 实例串行化
        with self._ph_lock:
            # double-check：可能已被另一线程升级过
            cur = self._read_raw(rel)
            if cur is None:
                return None
            if not cur.meta.get("pipeline"):
                return cur

            old_meta = dict(cur.meta)
            old_body = cur.body
            self._runner(cur, rel)
            self.invalidate(rel)

            new_ch = self._read_raw(rel)
            if new_ch is None:
                _log.debug("vfs.read 占位符 runner 后新章节不存在 rel=%s", rel)
                return None
            if _merge_placeholder_meta(new_ch, old_meta, old_body):
                _log.debug("vfs.read 合并 frontmatter rel=%s keys=%s",
                           rel, sorted(new_ch.meta.keys()))
                # 清空 raw 让 to_raw 重新序列化；写回磁盘
                new_ch.raw = ""
                self._write_raw(self._phys_for(rel, new_ch.is_volume),
                                new_ch.to_raw())
                self.invalidate(rel)
            return new_ch

    def update(self, rel: str, data: UpdateData, *,
               force: bool = False) -> Chapter:
        rel = _norm(rel)
        if rel == "" and isinstance(data, dict) and \
                str(data.get("type", "")).lower() == "volume":
            pass
        elif not rel:
            raise ValueError("rel 不能为空（章节必须挂载在卷下）")

        meta, body, is_volume = self._coerce(data)

        if not force and self.exist(rel):
            raise FileExistsError(f"节点已存在: {rel}")

        ch = Chapter(rel=rel, meta=meta, body=body, is_volume=is_volume)
        self._write_raw(self._phys_for(rel, is_volume), ch.to_raw())

        # 章节 → 卷的迁移：删除同名 .md
        if is_volume and rel and self._is_file(f"{rel}.md"):
            self._remove_file(f"{rel}.md")

        self.invalidate(rel)
        return ch

    def delete(self, rel: str) -> bool:
        rel = _norm(rel)
        if not rel:
            return False
        removed = False
        if self._is_file(f"{rel}.md"):
            removed |= self._remove_file(f"{rel}.md")
        idx = self._index_phys(rel)
        if self._is_file(idx):
            removed |= self._remove_file(idx)
        self._try_rmdir(rel)
        self.invalidate(rel)
        return removed

    def list(self, rel: str = "", *,
             offset: int = 0, limit: int = 0) -> list[Node]:
        nodes = list(self.iter_scan(rel))
        if offset or limit:
            end = offset + limit if limit else None
            nodes = nodes[offset:end]
        return nodes

    def iter_scan(self, rel: str = "") -> Generator[Node, None, None]:
        """逐条产出 ``rel`` 的直接子节点（过滤与顺序同 :meth:`list`）。

        - 目录签名命中 ``_list_cache``：按缓存顺序 ``yield``（零解析）；
        - 未命中：先用 :meth:`_candidates` 拿**已排序**的候选（不解析 front
          matter），再逐条解析产出 —— 首条可见只等 1 个条目；
        - ``_list_cache`` 只在**扫描正常结束**时写回：消费方中途断开 / 异常
          退出都不会留下半份缓存。
        """
        rel = _norm(rel)
        d = self._dir_path(rel)
        if d is None or not d.is_dir():
            return
        sig = self._signature(d)
        cached = self._list_cache.get(rel)
        if cached and cached[0] == sig:
            yield from cached[1]
            return
        out: list[Node] = []
        for p, name, is_volume in self._candidates(d):
            node = self._node_of(p, name, is_volume, rel)
            out.append(node)
            yield node
        self._list_cache[rel] = (sig, out)

    def count_children(self, rel: str = "") -> int:
        """``rel`` 的**直接**子条目数（廉价：只判目录项，不解析 front matter）。"""
        d = self._dir_path(_norm(rel))
        if d is None or not d.is_dir():
            return 0
        return len(self._candidates(d))

    def count(self, rel: str = "") -> tuple[int, int]:
        """递归统计：``(卷数, 章节数)``。

        口径与 :meth:`list` / :meth:`count_children` **完全一致**：走
        :meth:`_candidates`，即跳过 ``.`` 前缀的隐藏条目与 ``_index.md``，
        也不会递归进隐藏目录（``os.walk`` 会把 ``.cache`` 之类的隐藏目录计成
        卷、把其中的 md 计成章节，与列表/搜索对不上）。
        """
        d = self._dir_path(_norm(rel))
        if d is None or not d.is_dir():
            return (0, 0)
        n_vol = 0
        n_md = 0
        stack = [d]
        while stack:
            for p, _name, is_vol in self._candidates(stack.pop()):
                if is_vol:
                    n_vol += 1
                    stack.append(p)
                else:
                    n_md += 1
        return (n_vol, n_md)

    # ------------------------------------------------------------------ #
    # 私有：数据规范化
    # ------------------------------------------------------------------ #

    @staticmethod
    def _coerce(data: UpdateData) -> tuple[FreeDict, str, bool]:
        if isinstance(data, Chapter):
            data.parse()
            return dict(data.meta), data.body, bool(data.is_volume)
        if isinstance(data, dict):
            d = dict(data)
            body = str(d.pop("body", ""))
            t = str(d.pop("type", "chapter")).lower()
            is_volume = (t == "volume")
            d["type"] = t
            return d, body, is_volume
        if isinstance(data, str):
            meta = parse_front_matter(data)
            body = strip_front_matter(data)
            t = str(meta.get("type", "chapter")).lower()
            is_volume = (t == "volume")
            meta["type"] = t
            return meta, body, is_volume
        raise TypeError(f"update 不接受 {type(data).__name__}")

    @staticmethod
    def _phys_for(rel: str, is_volume: bool) -> str:
        if not rel:
            return "_index.md"
        return f"{rel}/_index.md" if is_volume else f"{rel}.md"

    @staticmethod
    def _index_phys(rel: str) -> str:
        return "_index.md" if not rel else f"{rel}/_index.md"

    # ------------------------------------------------------------------ #
    # 私有：路径
    # ------------------------------------------------------------------ #

    def _abs(self, rel: str) -> Optional[Path]:
        if rel in ("", "."):
            return self._root
        parts = [x for x in rel.split("/") if x and x != "."]
        if has_dotdot(rel):
            return None
        p = (self._root.joinpath(*parts)).resolve()
        # 字符串前缀比较会让 ``content-backup`` 这类同名前缀的兄弟目录被
        # 误判为「在根内」，这里走 lectora.utils.paths 的路径包含语义。
        if not is_contained(p, self._root):
            return None
        return p

    def _dir_path(self, rel: str) -> Optional[Path]:
        p = self._abs(rel)
        return p if p and p.is_dir() else None

    # ------------------------------------------------------------------ #
    # 私有：字节级读写
    # ------------------------------------------------------------------ #

    def _is_file(self, rel: str) -> bool:
        p = self._abs(rel)
        return bool(p and p.is_file())

    def _read_bytes(self, rel: str) -> bytes:
        p = self._abs(rel)
        if p is None or not p.is_file():
            return b""
        try:
            return p.read_bytes()
        except OSError:
            return b""

    def _read_text(self, rel: str) -> str:
        data = self._read_bytes(rel)
        if not data:
            return ""
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("gb18030", errors="replace")

    def _write_raw(self, rel: str, text: str) -> None:
        p = self._abs(rel)
        if p is None:
            raise ValueError(f"路径不合法: {rel}")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def _remove_file(self, rel: str) -> bool:
        p = self._abs(rel)
        if p is None or not p.is_file():
            return False
        try:
            p.unlink()
            return True
        except OSError:
            return False

    def _try_rmdir(self, rel: str) -> None:
        p = self._abs(rel)
        if p is None or not p.is_dir():
            return
        try:
            next(p.iterdir())
        except StopIteration:
            try:
                p.rmdir()
            except OSError:
                pass
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    # 私有：章节读取
    # ------------------------------------------------------------------ #

    def _read_raw(self, rel: str) -> Optional[Chapter]:
        if rel and self._is_file(f"{rel}.md"):
            raw = self._read_text(f"{rel}.md")
            return self._parse(rel, raw, is_volume=False)
        idx = self._index_phys(rel)
        if self._is_file(idx):
            raw = self._read_text(idx)
            return self._parse(rel, raw, is_volume=True)
        return self._virtual_dir(rel)

    def _virtual_dir(self, rel: str) -> Optional[Chapter]:
        """目录存在但缺 ``_index.md`` → 合成一个空卷节点（**不落盘**）。

        为什么在**读侧**兜底：``_candidates`` 早就把目录当卷列出来（网页树里看得见
        ``Sudugu/``），但点进去 ``read`` 拿到 ``None`` → 「章节不存在」404。缺的只是
        这一档：目录**本身就是节点**，``_index.md`` 是它的元数据，不是它的存在条件。

        为什么不动 :meth:`exist`：它的语义是「**物理节点**落盘了吗」，是写侧判据
        （``update`` 的 ``FileExistsError``、``write_index_if_missing`` 的跳过）。
        读得到 ≠ 已落盘 —— 一旦把 ``exist`` 改宽，``_index.md`` 就永远不会被补写。

        空 meta / 空 body / ``is_volume=True``：调用方（``get_md`` / ``dir_chain``
        / 网页）拿到一个标题为目录名、正文为空的**可浏览卷**，与 :meth:`_node_of`
        对无索引卷的取法一致（``meta.get("title") or name``）。根目录不兜底 ——
        它的索引由 :func:`..pipeline.source.ensure_root_index` 负责补。
        """
        if not rel or self._dir_path(rel) is None:
            return None
        return Chapter(rel=rel, meta={}, body="", is_volume=True,
                       title=rel.rsplit("/", 1)[-1], _parsed=True)

    @staticmethod
    def _parse(rel: str, raw: str, *, is_volume: bool) -> Chapter:
        return Chapter.from_raw(rel, raw, is_volume=is_volume)

    # ------------------------------------------------------------------ #
    # 私有：目录扫描
    # ------------------------------------------------------------------ #

    def _signature(self, d: Path) -> tuple[int, ...]:
        sig = []
        try:
            sig.append(d.stat().st_mtime_ns)
        except OSError:
            sig.append(0)
        try:
            for p in d.iterdir():
                try:
                    sig.append(p.stat().st_mtime_ns)
                except OSError:
                    sig.append(0)
        except OSError:
            pass
        return tuple(sig)

    def _candidates(self, d: Path) -> list[tuple[Path, str, bool]]:
        """``(path, 节点名, 是否卷)``，已按节点名排序，不解析内容。

        节点名与 :meth:`list` 产出的 ``Node.name`` 一致（卷用目录名、章节用
        去掉 ``.md`` 的文件名），过滤规则也完全一致 —— 因此
        :meth:`count_children` 的计数与 :meth:`iter_scan` 的产出条数必然吻合。

        排序只看节点名，卷与章节**混排**：卷名就是它的节点 id，不能因为
        「它是目录」就整体浮到章节之前（那会把 ``Huiji/0002`` .. ``Huiji/2077``
        的章节序列截断成「先 12 个卷、再 2206 章」）。
        """
        try:
            items = list(d.iterdir())
        except OSError:
            items = []

        out: list[tuple[Path, str, bool]] = []
        for p in items:
            if is_hidden_name(p.name) or p.name == "_index.md":
                continue
            if p.is_dir():
                out.append((p, p.name, True))
            elif p.suffix.lower() == ".md":
                out.append((p, p.stem, False))
        out.sort(key=lambda c: _natural_key(c[1]))
        return out

    def _node_of(self, p: Path, name: str, is_volume: bool, rel: str) -> Node:
        """把单个目录项解析成 :class:`Node`（只读前 8KB front matter）。"""
        if is_volume:
            meta = self._read_meta_path(p / "_index.md")
            kind = "volume"
        else:
            meta = self._read_meta_path(p)
            kind = "chapter"
        return Node(
            rel=f"{rel}/{name}".strip("/"), name=name,
            title=str(meta.get("title") or name),
            kind=kind, meta=meta, n=0,
        )

    def _read_meta_path(self, p: Path) -> FreeDict:
        try:
            with open(p, "rb") as f:
                head = f.read(8192)
        except OSError:
            return {}
        return parse_front_matter(head.decode("utf-8", errors="replace"))


__all__ = ["VFS"]