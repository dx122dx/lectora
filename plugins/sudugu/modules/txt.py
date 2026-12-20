# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``get-txt`` / ``split-txt``：整本 TXT 分包的下载与切章。

切章策略：**书籍页目录是唯一权威**，TXT 只提供正文。
做法是拿目录里的标题当「扫描指针」去走文本：

    - 标题必须按目录顺序逐个出现；
    - 少一个、多一个、顺序错位 → 报错中止（宁可不全，不要错版）；
    - 下载失败的分包覆盖的章节留空 body，交给 ``fill-chapters`` 用 HTML 兜底。

中转缓存（``get-txt`` 写、``split-txt`` 读）：

    <cache>/meta.json       书籍信息 + 分包下载 / 缺失情况（含身份指纹）
    <cache>/part-0001.txt   分包正文（按 p 命名）

复用缓存**必须有凭据**：分包序号 ``p`` 不足以标识内容（站点重新分包 /
章节范围变化后同序号的分包内容完全不同）。每次复用都要与上次落盘的
``identity``（URL + 标签 + 章节范围）和 ``bytes`` 交叉校验，三者一致才算
命中。

``<cache>`` 是**本模块私有的 assets 区**（URI：``get|open://assets/modules/
<ns>:get-txt/cache/<book_id>/``），**跨多次 ``sources update`` 留存** ——
中断或限速失败后再跑一次，已下好的分包直接复用，只补缺包；
``force: true`` 强制全量重下。

所有缓存读写都经 ``ctx.reader.assets``（用本插件自己的 token）：插件不拼 assets
路径、不写 content/。``split-txt`` 消费的是 get-txt 在任务临时目录下开出的
子目录（流式拷自缓存），管线 dispose 它不影响缓存。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, NamedTuple, Optional, TypedDict
from urllib.parse import urlsplit

from lectora.utils.console import stage
from lectora.components.content.frontmatter import front_matter
from lectora.components.content.model import Chapter
from lectora.facade import FacadeError
from lectora.components.module import bundle as B
from lectora.components.module.bundle import Bundle, BundleGroup
from lectora.components.module.context import ModuleContext
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.module.policy import ParallelPolicy, RetryPolicy
from lectora.components.pipeline.guards import only_as_group, only_bundle
from lectora.typecheck import check_meta

from .book import BOOK_KIND, parse_part_range
from .common import (DEFAULT_JITTER, DEFAULT_MIN_INTERVAL,
                     DEFAULT_READ_TIMEOUT, FetchError, SiteResolver,
                     clean_text, decode_bytes, strip_edges)


class _SplitMeta(TypedDict, total=False):
    """``meta.json`` 里能精确判型的顶层键。

    ``book`` / ``downloaded`` 是自由结构（站点字段会变），写进契约只会对合法
    缓存误报，改由使用点做结构检查。
    """
    covered: list[int]


_META_NAME = "meta.json"
_PART_NAME = "part-%04d.txt"

#: 模块级缓存区的模块名（module assets：``assets/modules/<ns>:<name>``；
#: 写者与读者都在本模块，与每源 token 的 ``modules/<ns>:*/**`` 授权对齐）
_MODULE_NAME = "get-txt"

# 无来源信息时的兜底缓存区（测试 / 手工调用；与每源 token 的
# ``open://assets/cache/**`` 授权对齐）
_FALLBACK_CACHE = "cache/sudugu"


# --------------------------------------------------------------------------- #
# 缓存区（URI）：布局归 core —— 这里只给 assets 语义路径，不碰文件系统
# --------------------------------------------------------------------------- #

def cache_prefix(ctx: ModuleContext, book_id: str) -> str:
    """书籍缓存目录（assets 相对路径）。

    键是**站点书籍 id**（不是源名）：同一本书换源名 / 被多个源引用时，
    缓存都接着用。有源身份 → 模块级私有区
    ``modules/<ns>:<模块>/cache/<book_id>``（每源 token 的
    ``open://assets/modules/<ns>:*/**`` 授权范围）；无源身份（测试 /
    手工调用）→ 共享区 ``cache/sudugu/<book_id>``。
    """
    bid = str(book_id or "").strip()
    if not bid:
        raise ValueError("cache_prefix 需要 book_id（缓存按书籍 id 键控）")
    ns = (ctx.source_ns or "").strip()
    if not ns:
        return f"{_FALLBACK_CACHE}/{bid}"
    return f"modules/{ns}:{_MODULE_NAME}/cache/{bid}"


def cache_uri(ctx: ModuleContext, book_id: str, filename: str) -> str:
    """缓存区里某个文件的 assets 相对路径（配合 ``ctx.reader.assets`` 使用）。"""
    return f"{cache_prefix(ctx, book_id)}/{filename}"


def part_identity(part: dict) -> str:
    """分包的身份指纹：URL + 标签 + 章节范围。

    缓存键不能只看序号 ``p`` —— 站点重新分包后，同序号的分包内容会完全
    不同。指纹与上次的 meta 记录不一致 → 视为未命中。
    """
    rng = part.get("range")
    rng_txt = f"{rng[0]}-{rng[1]}" if rng else "-"
    return f"{part.get('url') or ''}|{part.get('label') or ''}|{rng_txt}"


def _read_prev_meta(ctx: ModuleContext, cache: str) -> dict[int, dict]:
    """读上一次落盘的 meta（按 ``p`` 索引）；没有 / 读不出 → ``{}``。

    没有凭据的缓存文件不会被直接复用（宁可重下，不要用陈旧内容）。
    """
    try:
        with ctx.reader.assets.get(f"{cache}/{_META_NAME}") as f:
            raw = json.loads(f.read().decode("utf-8"))
    except (FacadeError, OSError, ValueError, UnicodeDecodeError):
        return {}
    out: dict[int, dict] = {}
    for rec in (raw.get("downloaded") or []) if isinstance(raw, dict) else []:
        if not isinstance(rec, dict) or rec.get("p") is None:
            continue
        try:
            out[int(rec["p"])] = rec
        except (TypeError, ValueError):
            continue
    return out


def _probe(ctx: ModuleContext, uri: str) -> Optional[int]:
    """探测缓存命中：``get://`` 打得开且非空 → 字节数，否则 ``None``。

    半截文件（0 字节）不算命中。
    """
    try:
        with ctx.reader.assets.get(uri) as f:
            size = f.seek(0, os.SEEK_END)
    except (FacadeError, OSError, ValueError):
        return None
    return size if size > 0 else None


def _truncate(ctx: ModuleContext, uri: str) -> None:
    """把缓存文件截断成 0 字节（公开 API 没有删除语义）。

    0 字节按「未缓存」处理，效果等价于删掉半成品；尽力而为，不抛错。
    """
    try:
        ctx.reader.assets.open(uri, mode="wb").close()
    except Exception:                                # noqa: BLE001
        pass


def _write_text(ctx: ModuleContext, uri: str, text: str) -> None:
    """把文本写进缓存文件。"""
    try:
        ctx.reader.assets.write_bytes(uri, text.encode("utf-8"))
    except FacadeError as e:
        raise RuntimeError(f"缓存不可写（{uri}）：{e.message}") from e


def _handoff(ctx: ModuleContext, uri: str, dest: Any) -> None:
    """把缓存文件流式写进临时目录里的同名文件。"""
    try:
        handle = ctx.reader.assets.get(uri)
    except FacadeError as e:
        raise RuntimeError(f"缓存读取失败（{uri}）：{e.message}") from e
    with handle as f, open(dest, "wb") as out:
        shutil.copyfileobj(f, out)


# --------------------------------------------------------------------------- #
# 分包范围 / 切章（纯函数，便于离线单测）
# --------------------------------------------------------------------------- #

def resolve_part_ranges(parts: list[dict], toc_len: int
                        ) -> tuple[list[dict], bool]:
    """给每个分包补 ``range``（1 起、含端点），返回 ``(新列表, 全部已知)``。

    单包且标签无范围信息时，就是整本；多包却认不出范围 → ``False``（调用方
    退化为「按整体对齐」处理）。
    """
    out: list[dict] = []
    for p in parts:
        item = dict(p)
        r = parse_part_range(str(item.get("label") or ""))
        if r is None and len(parts) == 1:
            r = (1, toc_len)
        if r is not None:
            start, end = r
            start = max(1, start)
            end = min(end, toc_len)
            r = (start, end) if end >= start else None
        item["range"] = r
        out.append(item)
    known = all(x["range"] is not None for x in out)
    for item in out:
        if item["range"] is None:
            item["range"] = (1, toc_len)
    return out, known


def covered_indices(downloaded: list[dict], toc_len: int,
                    all_known: bool) -> list[int]:
    """已下载分包覆盖了哪些 toc 下标（0 起）。

    范围未知时无法定位缺失 → 退化为「全部视为已覆盖」，这样至少能把整本
    对齐校验跑完（真缺包时由 ``split-txt`` 报错位）。
    """
    if not all_known:
        return list(range(toc_len))
    idx: set[int] = set()
    for d in downloaded:
        start, end = d["range"]
        idx.update(range(start - 1, min(end, toc_len)))
    return sorted(i for i in idx if 0 <= i < toc_len)


class TitleSplitter:
    """按目录标题扫描正文的**流式**切分器（不持有全文）。

    ``feed(chunk)`` 可任意切块（含把一行切成两半、CRLF 跨块）；
    ``finish()`` 返回 ``{toc 下标: 原始行列表}``。峰值内存是「单包 + 当前章
    缓冲」，而不是「全文 + 全文行表」。
    """

    def __init__(self, titles: list[str], covered: list[int]) -> None:
        self._wanted = [clean_text(titles[i]) for i in covered]
        self._covered = list(covered)
        self._pos = 0
        self._cur: Optional[int] = None
        self._buf: list[str] = []
        self._found: dict[int, list[str]] = {}
        self._partial = ""          # 尚未成行的尾巴
        self._cr_pending = False    # 尾巴以 CR 结尾，等下一块判定 CRLF

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        data = self._partial + chunk
        self._partial = ""
        if self._cr_pending:
            if data.startswith("\n"):       # 上一块的 CR 属于 CRLF → 吞掉 LF
                data = data[1:]
            self._cr_pending = False
        if data.endswith("\r"):
            # CR 先当行结束符；若是 CRLF，下一块的 LF 会被上面吞掉
            self._cr_pending = True
            data = data[:-1] + "\n"
        data = data.replace("\r\n", "\n").replace("\r", "\n")
        lines = data.split("\n")
        self._partial = lines[-1]
        for line in lines[:-1]:
            self._line(line)

    def finish(self) -> dict[int, list[str]]:
        if self._partial:
            self._line(self._partial)
            self._partial = ""
        if self._cur is not None:
            self._found[self._cur] = self._buf
            self._cur = None
            self._buf = []
        return self._found

    def _line(self, raw: str) -> None:
        line = clean_text(raw)
        if self._cur is None:
            if (line and self._pos < len(self._wanted)
                    and line == self._wanted[self._pos]):
                self._cur = self._covered[self._pos]
                self._pos += 1
                self._buf = []
            return
        if (line and self._pos < len(self._wanted)
                and line == self._wanted[self._pos]):
            self._found[self._cur] = self._buf
            self._cur = self._covered[self._pos]
            self._pos += 1
            self._buf = []
        else:
            self._buf.append(raw)


def split_lines(text: str, titles: list[str], covered: list[int]
                ) -> dict[int, list[str]]:
    """用目录标题当指针扫描正文，返回 ``{toc 下标: 原始行列表}``。

    一次性切分的薄包装；流式场景请直接用 :class:`TitleSplitter`。
    """
    sp = TitleSplitter(titles, covered)
    sp.feed(text)
    return sp.finish()


def lines_to_body(buf: list[str]) -> str:
    """原始行 → markdown 正文（去全角缩进，非空行各成一段）。"""
    paras = [strip_edges(x) for x in buf]
    paras = [x for x in paras if x]
    return "\n\n".join(paras)


def build_chapter(rel: str, title: str, author: str, body: str) -> Chapter:
    """章节 front matter 由 ``content.frontmatter.front_matter`` 统一渲染（PyYAML）。"""
    fm: dict = {"title": title}
    if author:
        fm["author"] = author
    raw = front_matter(fm) + "\n" + (body or "").rstrip("\n") + "\n"
    return Chapter.from_raw(rel, raw)


# 速读谷可用根址维护在 assets/local/plugins/sudugu/urls.json 的 "urls" 键；
# 封面等站内资源统一走该 url-bases，阅读时才会经 stream_image 改写进图片缓存。
# 注意用 $ 语法（urls.json$urls）而非 @：@ 默认只读 constants.json，
# 会把 urls.json 当目录去读 urls.json/constants.json。
_SUDUGU_NS = "sudugu"


def _cover_to_asset_uri(cover: str) -> str:
    """把封面地址改写成 ``url-bases://.../urls.json/@urls?path=<相对路径>``。

    站内资源靠 urls.json 维护可用根址；只取 path 部分（绝对地址则去掉 host），
    由 url-bases 拼出实际 http(s) URL，从而能进图片缓存。
    """
    cover = (cover or "").strip()
    if not cover:
        return ""
    if cover.startswith("http://") or cover.startswith("https://"):
        cover = urlsplit(cover).path
    cover = cover.lstrip("/")
    if not cover:
        return ""
    # 用 f-string 拼：沙箱禁掉 str.format（字段名能顺着对象图读属性）。
    return (f"url-bases://assets/local/plugins/{_SUDUGU_NS}"
            f"/urls.json$urls?path={cover}")


def build_index(book: dict) -> Chapter:
    """书目根目录（``_index.md``）的卷节点。

    front matter 只保留结构化的 ``type: volume`` 与卷名 ``title``（供目录树显示）；
    作者 / 最后更新 / 封面 / 描述等展示内容写在 ``---`` 下方的 body 里，
    由 ``update-library`` 渲染成书籍落地页。封面走 ``url-bases`` 引用（见
    ``_cover_to_asset_uri``），这样阅读时才会进图片缓存。
    """
    title = str(book.get("title") or "").strip()
    fm: dict[str, Any] = {"type": "volume"}
    if title:
        fm["title"] = title

    meta_lines: list[str] = []
    author = str(book.get("author") or "").strip()
    if author:
        meta_lines.append(f"**作者**：{author}")
    updated = str(book.get("updated") or "").strip()
    if updated:
        meta_lines.append(f"**最后更新**：{updated}")
    status = str(book.get("status") or "").strip()
    if status:
        meta_lines.append(f"**状态**：{status}")
    category = str(book.get("category") or "").strip()
    if category:
        meta_lines.append(f"**分类**：{category}")
    words = str(book.get("words") or "").strip()
    if words:
        meta_lines.append(f"**字数**：{words}")

    body_parts: list[str] = []
    cover = str(book.get("cover") or "").strip()
    if cover:
        cover = _cover_to_asset_uri(cover)
    if cover:
        body_parts.append(f"![封面]({cover})")
    if meta_lines:
        body_parts.append("\n".join(meta_lines))
    intro = str(book.get("intro") or "").strip()
    if intro:
        body_parts.append("## 简介\n\n" + intro)
    body = "\n\n".join(body_parts).rstrip("\n") + "\n" if body_parts else ""

    return Chapter(rel="", meta=fm, body=body, is_volume=True,
                   title=title, author=author)


# --------------------------------------------------------------------------- #
# get-txt
# --------------------------------------------------------------------------- #

class _PartSlot(NamedTuple):
    """一个分包的下载坐标：进度序号 + 缓存位置 + 身份指纹。"""

    idx: int
    total: int
    fname: str
    uri: str
    identity: str
    label: str


def _cached_part(ctx: ModuleContext[Any], part: dict, slot: _PartSlot,
                 prev: dict[int, dict], force_all: bool) -> Optional[dict]:
    """缓存命中且凭据一致 → 返回可复用记录；否则 None（调用方重下）。

    复用必须三项同时吻合：``identity``（URL + 标签 + 章节范围）与
    ``bytes`` 与上次落盘一致，否则同序号的分包内容可能是别的书段。
    """
    size = None if force_all else _probe(ctx, slot.uri)
    if size is None:
        return None
    rec = prev.get(int(part.get("p") or slot.idx))
    if rec is None:
        ctx.log.info(f"  分包 {slot.idx} 缓存缺少凭据，重下")
    elif rec.get("identity") != slot.identity:
        ctx.log.info(f"  分包 {slot.idx} 分包定义已变化，重下")
    elif int(rec.get("bytes") or -1) != size:
        ctx.log.info(f"  分包 {slot.idx} 缓存大小与记录不符，重下")
    else:
        item = dict(part)
        item["file"] = slot.fname
        item["bytes"] = size
        item["identity"] = slot.identity
        return item
    return None


def _download_part(ctx: ModuleContext[Any], resolver: SiteResolver,
                   part: dict, slot: _PartSlot, bar: Any, *,
                   book_url: str, html_fallback: bool) -> Optional[dict]:
    """流式下载一个分包；抓取失败且允许回退时返回 None（由单页兜底）。"""
    ctx.log.info(f"下载分包 {slot.idx}/{slot.total}：{slot.label}")
    # 失败分支要么 return None 要么 raise → 走到下面时 got 必已赋值；
    # 显式初始化只为让类型检查器也证得出这一点。
    got = 0
    try:
        try:
            handle = ctx.reader.assets.open(slot.uri, mode="wb")
        except FacadeError as e:
            raise RuntimeError(
                f"缓存不可写（{slot.uri}）：{e.message}") from e
        # 直接流式写进句柄：不落本地中转文件，缓存只在 assets 区
        with handle as fh:
            with bar.child(slot.label or f"分包 {slot.idx}") as part_bar:
                got = resolver.download(
                    str(part["url"]), fh, referer=book_url or "",
                    on_bytes=part_bar.on_bytes)
    except FetchError as e:
        _truncate(ctx, slot.uri)
        if not html_fallback:
            raise
        ctx.log.info(f"⚠ 分包 {slot.idx} 下载失败，稍后用单页回退：{e}")
        return None
    except BaseException:        # 含 KeyboardInterrupt：半成品一律作废
        _truncate(ctx, slot.uri)
        raise
    item = dict(part)
    item["file"] = slot.fname
    item["bytes"] = got
    item["identity"] = slot.identity
    return item


def _write_handoff(ctx: ModuleContext[Any], cache: str, book_id: str,
                   meta: dict, files: list[str]) -> "Path":
    """落 meta 并把缓存文件拷进任务临时目录下的交接子目录。

    缓存不能当 ``Bundle.data`` 返回：管线会在下一步成功后 dispose 掉它，
    断点续传就废了。交接目录才是可消耗的产物。
    """
    _write_text(ctx, f"{cache}/{_META_NAME}",
                json.dumps(meta, ensure_ascii=False))
    temp_root = ctx.temp_dir
    if temp_root is None:
        raise RuntimeError("get-txt 缺少任务临时目录")
    handoff = temp_root / f"txt-{book_id or 'book'}"
    handoff.mkdir(parents=True, exist_ok=True)
    for fn in files:
        _handoff(ctx, f"{cache}/{fn}", handoff / fn)
    return handoff


@only_bundle(kind=BOOK_KIND, data=dict,
             msg="get-txt 需要 book bundle（data 为 dict）")
def _run_get_txt(bundle: Bundle[dict],
                 ctx: ModuleContext[_GetTxtParams]) -> Bundle:
    book = bundle.data
    params = ctx.params
    base = str(book.get("base_url") or "").rstrip("/")
    book_url = str(book.get("book_url") or "")
    book_id = str(book.get("book_id") or "")
    toc = list(book.get("toc") or [])
    parts = list(book.get("parts") or [])
    if not toc:
        raise RuntimeError("get-txt 需要目录（toc 为空）")
    if not parts:
        raise RuntimeError("get-txt 需要 TXT 分包列表（parts 为空）")

    min_interval = float(params.get("min_interval") or DEFAULT_MIN_INTERVAL)
    jitter = float(params.get("jitter") or DEFAULT_JITTER)
    read_timeout = float(params.get("read_timeout") or DEFAULT_READ_TIMEOUT)
    html_fallback = bool(params.get("html_fallback", True))
    force_all = bool(params.get("force", False))

    # 域名候选：采用上游 get-book 命中的域名（随 bundle 传递），失败时按
    # 配置 / 缓存 / 默认依次兜底。
    resolver = SiteResolver(ctx, min_interval=min_interval, jitter=jitter,
                            read_timeout=read_timeout)
    if base:
        resolver.adopt(base)

    parts, all_known = resolve_part_ranges(parts, len(toc))
    total = len(parts)

    # 模块级中转缓存区（键为书籍 id）：跨多次 `sources update` 复用，
    # 失败的分包下次只补缺包、不重下整本。读写全走 ctx.reader.assets（本插件
    # 自己的 token）—— 不碰 content/。
    cache = cache_prefix(ctx, book_id)

    downloaded: list[dict] = []
    missing: list[dict] = []

    # 上一次落盘的凭据（按 p 索引）；force / 无 meta → 不复用
    prev = {} if force_all else _read_prev_meta(ctx, cache)

    # 两条轨：主轨 = 分包计数（下方），子轨 = 当前分包字节（上方；端点无
    # Content-Length，只能是不确定态 + 已下字节/速度）。
    with stage(ctx.progress, "分包下载", total=total) as bar:
        for i, part in enumerate(parts, 1):
            fname = _PART_NAME % int(part.get("p") or i)
            slot = _PartSlot(
                idx=i, total=total, fname=fname,
                uri=f"{cache}/{fname}",
                identity=part_identity(part),
                label=str(part.get("label") or ""))

            # 已缓存且凭据一致 → 直接复用，省下一次限速下载
            item = _cached_part(ctx, part, slot, prev, force_all)
            if item is not None:
                downloaded.append(item)
                bar.advance(1, current=slot.label)
                ctx.log.info(f"  分包 {i} 已缓存，跳过"
                             f"（{item['bytes'] / 1048576:.1f} MB）")
                continue

            item = _download_part(ctx, resolver, part, slot, bar,
                                  book_url=book_url,
                                  html_fallback=html_fallback)
            if item is None:
                missing.append(part)
                continue
            downloaded.append(item)
            bar.advance(1, current=slot.label)
            ctx.log.info(f"  分包 {i} 完成"
                         f"（{item['bytes'] / 1048576:.1f} MB）")

    if not downloaded:
        raise RuntimeError("没有任何分包下载成功，放弃")

    meta = {
        "book": {k: v for k, v in book.items() if k != "parts"},
        "parts": parts,
        "downloaded": downloaded,
        "missing": missing,
        "all_ranges_known": all_known,
        "covered": covered_indices(downloaded, len(toc), all_known),
    }
    handoff = _write_handoff(ctx, cache, book_id, meta,
                             [_META_NAME] + [d["file"] for d in downloaded])

    return Bundle(data=handoff,
                  meta={"kind": B.BUILTIN_DIRECTORY,
                        "n_parts": len(downloaded),
                        "n_missing": len(missing),
                        "cache": cache})


class _GetTxtParams(TypedDict, total=False):
    html_fallback: bool
    force: bool
    min_interval: float
    jitter: float
    read_timeout: float
    retry: dict[str, Any]


GET_TXT = Module(
    manifest=ModuleManifest(
        id="get-txt",
        name="抓整本 TXT",
        io={BOOK_KIND: B.BUILTIN_DIRECTORY},
        description="逐包流式下载整本 TXT 到模块私有缓存区（assets 区，经 URI；串行 + 节流，支持缺包复用）",
        params=_GetTxtParams,
        user_params=["html_fallback", "force"],
        parallel=ParallelPolicy(mode="raw", exclusive=True),
        retry=RetryPolicy(max_times=3, delay=5.0),
        # 本模块经 ctx.reader.assets 做的事：读写本源缓存区（``{ns}`` /
        # ``{name}`` 由执行时的源信息替换；占位符 pipeline 按它派生最小权限 token）。
        uri_permissions=(
            "get://assets/sources/{ns}:{name}/**",
            "open://assets/sources/{ns}:{name}/**",
        ),
    ),
    run=_run_get_txt,
)


# --------------------------------------------------------------------------- #
# split-txt
# --------------------------------------------------------------------------- #

@only_as_group(kind=B.BUILTIN_DIRECTORY,
               msg="split-txt 需要 directory 组（每项一个交接目录）")
def _run_split_txt(group: BundleGroup[Any],
                   ctx: ModuleContext[_SplitTxtParams]) -> BundleGroup[Any]:
    # 章节序号与书目目录一一对应（missing 索引要回查 toc），多本合并会让索引
    # 指向另一本书的章节，因此本步骤只接受单本。
    if len(group.items) != 1:
        raise RuntimeError(
            f"split-txt 只接受单个交接目录，收到 {len(group.items)} 个")
    root = group.items[0].data
    if not hasattr(root, "is_dir") or not root.is_dir():
        raise RuntimeError("split-txt 需要 data 为目录")
    meta_path = root / _META_NAME
    if not meta_path.is_file():
        raise RuntimeError(f"split-txt 缺少 {_META_NAME}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    check_meta(meta, _SplitMeta, where=str(meta_path))
    book = meta.get("book") if isinstance(meta, dict) else None
    if not isinstance(book, dict):
        raise RuntimeError(f"{_META_NAME} 缺少 book 对象：{meta_path}")
    toc = list(book.get("toc") or [])
    downloaded = list(meta.get("downloaded") or [])
    covered = list(meta.get("covered") or [])
    author = str(book.get("author") or "")

    titles = [str(x.get("title") or "") for x in toc]
    # 逐包喂入流式切分器：整本拼成大字符串再 split 的峰值 ≈ 全文 ×3
    # （chunks + join + 行表）。
    splitter = TitleSplitter(titles, covered)
    for d in sorted(downloaded, key=lambda x: int(x.get("p") or 0)):
        f = root / str(d["file"])
        if not f.is_file():
            raise RuntimeError(f"分包文件缺失: {f}")
        splitter.feed(decode_bytes(f.read_bytes()))

    found = splitter.finish()
    bodies: dict[int, str] = {}
    for idx in covered:
        buf = found.get(idx)
        body = lines_to_body(buf or [])
        if not body.strip():
            raise RuntimeError(
                f"TXT 与目录对齐失败：第 {idx + 1} 章"
                f"（{titles[idx]}）在已下载分包里没有正文 —— 已中止，"
                f"请检查分包是否完整")
        bodies[idx] = body

    chapters: list[Chapter] = []
    missing: list[int] = []
    for i, entry in enumerate(toc):
        rel = f"{i + 1:04d}"
        if i in bodies:
            body = bodies[i]
        else:
            body = ""
            missing.append(i)
        chapters.append(build_chapter(rel, titles[i], author, body))
    # 书目根目录卷：作者 / 最后更新 / 封面 / 描述等写进 _index.md
    chapters.append(build_index(book))

    if missing:
        ctx.log.info(f"⚠ {len(missing)} 章缺正文，稍后用单页回退补齐")
    ctx.log.info(f"切出 {len(chapters)} 章")

    return BundleGroup(
        items=[Bundle(data=ch, meta={"kind": B.BUILTIN_CHAPTER})
               for ch in chapters],
        meta={"kind": B.BUILTIN_CHAPTER,
              "n_md": len(toc),
              "toc": [{"title": t, "url": x.get("url") or ""}
                      for t, x in zip(titles, toc)],
              "missing": missing,
              "base_url": str(book.get("base_url") or ""),
              "book_url": str(book.get("book_url") or ""),
              "author": author,
              "title": str(book.get("title") or "")})


class _SplitTxtParams(TypedDict, total=False):
    retry: dict[str, Any]


SPLIT_TXT = Module(
    manifest=ModuleManifest(
        id="split-txt",
        name="切分章节",
        io={B.BUILTIN_DIRECTORY: B.BUILTIN_CHAPTER},
        description="按书籍页目录切分 TXT 为章节（错位即中止）",
        params=_SplitTxtParams,
        parallel=ParallelPolicy(mode="raw", exclusive=True),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_split_txt,
)


__all__ = ["GET_TXT", "SPLIT_TXT", "TitleSplitter",
           "resolve_part_ranges", "covered_indices", "split_lines",
           "lines_to_body", "build_chapter",
           "part_identity", "cache_prefix", "cache_uri"]
