# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置导出：docx-render / pdf-render / epub-render / txt-render。

图片预热（K9+）：
    1. 收集所有章节图片的候选 **http** URL（``asset_store.expand`` 展开
       ``url-bases://assets/...`` → http 列表）
    2. ``asset_store.submit(urls)`` —— 提交给常驻下载器，立即返回；
       进度条显示为 ``image-cache · warm``
    3. 逐章渲染；每章开始前 ``asset_store.wait(ch_urls)`` 阻塞
    4. 收尾：报统计（INFO）；失败 URL 已在 ``_download`` 内 DEBUG 打印

    ``asset_store.local(..., allow_download=True)`` 也走同一队列——即使
    某个 URL 未被 submit 提前入队，渲染时的同步 local 也会触发下载
    （阻塞该章）。

``warm_images=False``：不 submit；``local(allow_download=False)`` 只查
缓存；缺图渲染为 ``[图片：alt]`` / ``🖼 图片加载失败``。
"""
from __future__ import annotations

import html
import os
from pathlib import Path
from typing import (TYPE_CHECKING, Annotated, Any, Callable, Optional,
                    Sequence, TypedDict)

from lectora.components.content.model import Chapter
from lectora.components.pipeline.guards import only_as_group
from lectora.components.resource.types import ExportTarget
from lectora.core.session import Session
from lectora.typecheck import FreeDict
from lectora.utils.console import Stage, get_logger, stage
from lectora.utils.text import short_digest, validate_encoding, xml_safe

from .. import bundle as B
from ..bundle import Bundle, BundleGroup, ExportItem
from ..module import Module, ModuleManifest
from ..params import Param
from ..policy import ParallelPolicy, RetryPolicy

if TYPE_CHECKING:  # 仅类型：避免运行期循环导入
    from docx.document import Document as DocxDocument
    from docx.text.paragraph import Paragraph
    from lectora.components.content.library import ChainNode, Library
    from lectora.components.security import TokenLike
    from lectora.lib.markdown import LibraryLinks

    from ..context import ModuleContext


class VolumeGroup(TypedDict):
    """``_group_by_volume`` 返回的分卷组（封闭键，供目录/卷导出）。"""
    key: str
    chain: list[ChainNode]
    chapters: list[Chapter]
    volume_node: ChainNode
    volume_rel: str
    emit_volume: bool
    volume_body: str

_log = get_logger("builtins.export")

# =========================================================================== #
# 通用
# =========================================================================== #

_NO_VOLUME_NODE: ChainNode = {
    "name": "", "title": "", "path": "", "is_volume": False, "source": "",
}


def _find_volume_node(chain: list[ChainNode]) -> ChainNode:
    for c in reversed(chain):
        if c["is_volume"]:
            return c
    return _NO_VOLUME_NODE


def _header_label(chain: list[ChainNode], sep: str = " · ") -> str:
    sub = list(chain[1:]) if len(chain) > 1 else []
    while sub and not sub[-1]["is_volume"]:
        sub.pop()
    titles = [str(c["title"] or c["name"]) for c in sub]
    return sep.join(t for t in titles if t)


def _group_by_volume(lib: "Library", chapters: list[Chapter],
                     targets: list[ExportTarget]) -> Sequence[VolumeGroup]:
    dir_rels = {str(t.get("path", "")).strip("/")
                for t in (targets or [])
                if isinstance(t, dict) and t.get("kind") == "dir"}

    groups: list[VolumeGroup] = []
    for ch in chapters:
        chain = lib.dir_chain(ch.rel)
        vol_node = _find_volume_node(chain)
        vol_rel = vol_node["path"].strip("/")

        if groups and groups[-1]["volume_rel"] == vol_rel:
            groups[-1]["chapters"].append(ch)
            continue

        groups.append({
            "key": vol_rel,
            "chain": chain,
            "chapters": [ch],
            "volume_node": vol_node,
            "volume_rel": vol_rel,
            "emit_volume": bool(vol_rel and vol_rel in dir_rels),
            "volume_body": "",
        })

    for g in groups:
        g["volume_body"] = ""
        if g["emit_volume"] and g["volume_rel"]:
            vol_ch = lib.vfs.read(g["volume_rel"], load=False)
            if vol_ch is not None and vol_ch.body.strip():
                g["volume_body"] = vol_ch.body
    return groups


def _emit(st: Optional[Stage], done: int, current: str = "") -> None:
    """渲染进度：``st`` 是调用方开的 Stage；``None``（测试 / 直调）静默。"""
    if st is None:
        return
    try:
        st.update(done=done, current=current)
    except Exception:
        pass


def _warm_opts(opts: FreeDict) -> bool:
    return bool(opts.get("warm_images", True))


# --------------------------------------------------------------------------- #
# 图片 http URL 收集 + 逐章等待
# --------------------------------------------------------------------------- #

def _lib() -> "Library":
    """当前进程环境里的 Library（core 层 Session）。

    模块不持有 lib —— 环境由 Session 提供（internal 层不碰 ctx）。
    """
    from lectora.components.content.component import LibraryComponent

    return Session.current().get[LibraryComponent]()


def _tok(ctx: Optional["ModuleContext"]) -> Optional["TokenLike"]:
    """本次导出的**调用者 token**（谁调用就用谁的）。"""
    return getattr(ctx, "access_token", None) or None


def _body_image_urls(lib: "Library", body: str, rel: str,
                     token: Optional["TokenLike"] = None) -> list[str]:
    """收集一段 body 中引用的**候选 http URL**（用于预热）。

    图片集合来自节点树（``markdown.collect_images``）—— 与渲染器同源，
    不会出现「预热了渲染不认 / 渲染了没预热」。
    """
    from lectora.lib.markdown import collect_images, parse_safe

    refs = collect_images(parse_safe(body))
    urls: list[str] = []
    for _alt, src, _title in refs:
        urls.extend(lib.asset_store.expand(src, token))
    if refs:
        _log.debug("  _body_image_urls rel=%r img=%d urls=%d",
                   rel, len(refs), len(urls))
    return urls


def _all_image_urls(lib: "Library", groups: Sequence[VolumeGroup],
                    token: Optional["TokenLike"] = None) -> list[str]:
    urls: list[str] = []
    for g in groups:
        if g["emit_volume"] and g["volume_body"]:
            urls.extend(_body_image_urls(
                lib, g["volume_body"], g["volume_rel"], token))
        for ch in g["chapters"]:
            urls.extend(_body_image_urls(lib, ch.body, ch.rel, token))
    return urls


def _warm_submit(lib: "Library", groups: Sequence[VolumeGroup], opts: FreeDict,
                 token: Optional["TokenLike"] = None) -> int:
    """提交候选 http URL 给 AssetStore；返回实际入队数。

    - ``-1`` 表示未启用预热（``warm_images=False``）
    - ``0``  表示启用但无 URL 可提交（或全部已缓存）
    """
    if not _warm_opts(opts):
        return -1
    urls = _all_image_urls(lib, groups, token)
    if not urls:
        return 0
    n = lib.asset_store.submit(urls)
    _log.debug("_warm_submit: 候选 %d → 入队 %d", len(urls), n)
    return n


def _warm_report(ctx: Optional["ModuleContext"], lib: "Library",
                 before_failed: int, n_submitted: int) -> None:
    """统计一行 INFO；失败 URL 具体信息由 ``_download`` 在 DEBUG 打。"""
    after_failed = lib.asset_store.failed_count
    delta = after_failed - before_failed
    if ctx is None:
        return
    ctx.log.info(f"图片缓存：新增提交 {n_submitted} 张，失败 {delta}")


def _wait_chapter(lib: "Library", body: str, rel: str,
                  token: Optional["TokenLike"] = None) -> None:
    """等该段 body 引用的所有图完成（成功/失败都算完成）。"""
    urls = _body_image_urls(lib, body, rel, token)
    if urls:
        _log.debug("  wait_chapter rel=%r urls=%d", rel, len(set(urls)))
        lib.asset_store.wait(urls)


# =========================================================================== #
# txt-render
# =========================================================================== #

def _txt_body(lib: "Library", groups: Sequence[VolumeGroup], opts: "_TxtRenderParams",
              st: Optional[Stage] = None) -> str:
    """新 TXT：走统一 md 层（列表 / 表格 / 脚注都有结构）。"""
    from lectora.lib.markdown import parse_safe, render_with_notes

    parts: list[str] = []
    done = 0
    for g in groups:
        if g["emit_volume"]:
            vol_node = g["volume_node"]
            title = vol_node["title"]
            if title:
                parts.extend(["", title, "=" * 30])
            if g["volume_body"]:
                parts.append(render_with_notes(parse_safe(g["volume_body"])))
                parts.append("")
        for ch in g["chapters"]:
            parts.append(f"[{ch.rel.rsplit('/', 1)[-1]}] {ch.display_title}")
            parts.append("-" * 24)
            parts.append(render_with_notes(parse_safe(ch.raw)))
            parts.append("")
            done += 1
            _emit(st, done, ch.rel)
    return "\n".join(parts).strip("\n") + "\n"


@only_as_group(kind=B.BUILTIN_CHAPTER, data=Chapter,
               msg="txt-render 需要 chapter bundle")
def _run_txt_render(group: BundleGroup[Chapter],
                    ctx: "ModuleContext[_TxtRenderParams]") -> Bundle[ExportItem]:
    """TXT 渲染：编码校验 / 分卷分组 / 延迟写盘。"""
    chapters: list[Chapter] = [b.data for b in group.items]
    # 编码是开放取值（examples 只是建议）：先校验"是不是存在的 codec"，
    # 不必等到写盘那一刻才报错。
    enc = validate_encoding(ctx.params.get("encoding") or "utf-8")
    targets = (group.meta or {}).get("targets") or []
    groups = _group_by_volume(_lib(), chapters, targets)
    total = sum(len(g["chapters"]) for g in groups)
    # body 在 with 块内赋值，静态检查器不算「必赋值」→ 先给初值。
    body = ""
    with stage(ctx.progress, "渲染 TXT", total=total) as st:
        body = _txt_body(_lib(), groups, ctx.params, st)
    fname = f"{ctx.out_name}.txt"

    def write(target: Path) -> None:
        target.write_text(body, encoding=enc)

    return Bundle(data=ExportItem(filename=fname, write=write),
                  meta={"kind": B.BUILTIN_EXPORTABLE})


class _TxtRenderParams(TypedDict, total=False):
    # 任意 Python 编解码名都行（write_text(encoding=...)）：examples
    # 只是 UI 输入建议，不是能力上限。
    encoding: Annotated[str, Param(
        default="utf-8",
        examples=("utf-8", "gbk", "gb18030", "utf-16", "utf-8-sig"))]

TXT_RENDER = Module(
    manifest=ModuleManifest(
        id="txt-render",
        name="纯文本渲染",
        io={B.BUILTIN_CHAPTER: B.BUILTIN_EXPORTABLE},
        description="渲染为 .txt 内容（延迟写盘）",
        user_params=["encoding"],
        params=_TxtRenderParams,
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_txt_render,
)


# =========================================================================== #
# docx-render
# =========================================================================== #

_PAGE_SIZES = {"A4": (210, 297), "A5": (148, 210),
               "B5": (176, 250), "16K": (185, 260)}


class _DocxRenderParams(TypedDict, total=False):
    # 字体候选值来自本机清单（examples_from）；任意族名仍可用
    font: Annotated[str, Param(examples_from="get://fonts/local")]
    size_pt: Annotated[float, Param(default=12)]
    line_height: Annotated[float, Param(default=1.5)]
    columns: Annotated[int, Param(default=1)]
    page_size: Annotated[str, Param(enum=tuple(_PAGE_SIZES), default="A4")]
    margin_top_cm: Annotated[float, Param(default=2.5)]
    margin_bottom_cm: Annotated[float, Param(default=2.5)]
    margin_left_cm: Annotated[float, Param(default=3.0)]
    margin_right_cm: Annotated[float, Param(default=2.5)]
    header: Annotated[bool, Param(default=True)]
    page_numbers: Annotated[bool, Param(default=True)]
    warm_images: Annotated[bool, Param(default=True)]


def _set_east_asian_font(element: Any, font: str) -> None:
    from docx.oxml.ns import qn
    rPr = element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = rPr.makeelement(qn("w:rFonts"), {})
        rPr.insert(0, rFonts)
    rFonts.set(qn("w:eastAsia"), font)


def _run_font(run: Any, font: str, size: Any = None) -> None:
    """设字体 / 字号；``font`` 为空 = 不指定（交给 Word 默认，不写死字体名）。"""
    from docx.shared import Pt
    if font:
        run.font.name = font
        _set_east_asian_font(run._element, font)
    if size is not None:
        run.font.size = Pt(size)


def _paragraph_adder(doc: DocxDocument) -> Callable[[], Paragraph]:
    """返回 ``add_paragraph() -> Paragraph``，**与文档大小无关（O(1)）**。

    python-docx 的 ``Document.add_paragraph`` 每次都要走
    ``insert_element_before('w:sectPr')``，而 ``first_child_found_in`` 会
    **从头遍历 body 的全部子元素**（sectPr 恒定是最后一个）→ 每段 O(n)、
    整篇 O(n²)：整本导出会慢到十几分钟量级。

    这里自己造 ``w:p`` 直接插到 sectPr 之前，再用
    ``Paragraph`` 包一层，段落 / run 的 API 与 ``doc.add_paragraph()`` 完全
    一致。

    ``doc.add_section()`` 不会让缓存的引用失效：它把 body 级哨兵 sectPr 的
    **副本**放进新段落，哨兵本身仍是同一个元素，因此多卷分节文档可以沿用
    同一个工厂。
    """
    from docx.oxml.ns import qn

    body = doc.element.body
    sect_pr = body.find(qn("w:sectPr"))

    def add_paragraph() -> Paragraph:
        from docx.oxml import OxmlElement
        from docx.text.paragraph import Paragraph
        p = OxmlElement("w:p")
        if sect_pr is not None:
            sect_pr.addprevious(p)
        else:
            body.append(p)
        return Paragraph(p, doc._body)

    return add_paragraph


def _set_columns(section: Any, n: int) -> None:
    from docx.oxml.ns import qn
    sectPr = section._sectPr
    cols = sectPr.xpath("./w:cols")[0]
    cols.set(qn("w:num"), str(n))
    if n > 1:
        cols.set(qn("w:space"), "425")


def _docx_header_text(section: Any, text: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor
    section.header.is_linked_to_previous = False
    p = section.header.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.text = ""
    run = p.add_run(text)
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x88, 0x88, 0x88)


def _add_page_numbers(doc: Any) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    for section in doc.sections:
        footer = section.footer
        footer.is_linked_to_previous = False
        p = footer.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run()
        fld = run._r
        fld.append(fld.makeelement(qn("w:fldChar"),
                                   {qn("w:fldCharType"): "begin"}))
        instr = fld.makeelement(qn("w:instrText"),
                                {qn("xml:space"): "preserve"})
        instr.text = " PAGE "
        fld.append(instr)
        fld.append(fld.makeelement(qn("w:fldChar"),
                                   {qn("w:fldCharType"): "end"}))


def _docx_image_loader(
        lib: "Library",
        token: Optional["TokenLike"] = None,
) -> Callable[[str], Optional[bytes]]:
    """docx 渲染器的图片加载器：命中就给字节，未命中返回 None（渲染器出占位）。

    只读（``allow_download=False``）：本段图片已由 ``_wait_chapter`` 预热并
    等待完成，渲染阶段不再触发下载，避免某一章拖住整本导出。
    """
    def load(src: str) -> Optional[bytes]:
        asset = lib.asset_store.local(src, token, allow_download=False)
        if asset is None or not asset.exists():
            _log.debug("  img missing src=%r", src)
            return None
        return asset.read_bytes()

    return load


def _docx_links(lib: "Library", rel: str,
                meta: Optional[FreeDict] = None) -> Optional["LibraryLinks"]:
    """章内链接策略：站内链接在 docx 里没有跳转目标（渲染器退化为文字），
    未命中的链接若配了 wiki 路径则拼成绝对地址（与网页口径一致）。
    """
    from lectora.lib.markdown import LibraryLinks

    vfs = getattr(lib, "vfs", None)
    if vfs is None:                    # 无 VFS 环境（测试替身）：不做改写
        return None
    m = dict(meta or {})
    return LibraryLinks(vfs, rel,
                        wiki_base=str(m.get("wiki_base") or ""),
                        wiki_path=str(m.get("wiki_path") or ""))


def _write_docx(lib: "Library", groups: Sequence[VolumeGroup], opts: FreeDict,
                target: Path,
                ctx: Optional["ModuleContext"] = None,
                st: Optional[Stage] = None) -> None:
    from typing import cast

    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt

    from lectora.lib.markdown import parse_safe
    from lectora.lib.markdown.docx import (DocxRenderer, DocxStyle,
                                           table_factory)

    before_failed = lib.asset_store.failed_count
    n_submitted = _warm_submit(lib, groups, opts, _tok(ctx))

    try:
        font = str(opts.get("font") or "").strip()
        size = float(opts.get("size_pt", 12))
        lh = float(opts.get("line_height", 1.5))
        page = str(opts.get("page_size", "A4")).upper()
        mt = float(opts.get("margin_top_cm", 2.5))
        mb = float(opts.get("margin_bottom_cm", 2.5))
        ml = float(opts.get("margin_left_cm", 3.0))
        mr = float(opts.get("margin_right_cm", 2.5))
        show_header = bool(opts.get("header", True))
        page_numbers = bool(opts.get("page_numbers", True))
        columns = int(opts.get("columns", 1) or 1)
        w, h = _PAGE_SIZES.get(page, _PAGE_SIZES["A4"])

        doc = Document()
        # 段落与表格都走 O(1) 工厂：python-docx 的 add_paragraph / add_table
        # 每次都要扫 body 找末尾 sectPr，整篇会退化到 O(n²)。
        add_para = _paragraph_adder(doc)
        renderer = DocxRenderer(
            add_para=add_para, table_factory=table_factory(doc),
            load_image=_docx_image_loader(lib, _tok(ctx)),
            style=DocxStyle(font=font, size=size, line_height=lh),
        )
        style = cast(Any, doc.styles["Normal"])
        if font:                    # 没指定就不动样式字体（用 Word 默认）
            style.font.name = font
            _set_east_asian_font(style.element, font)
        style.font.size = Pt(size)
        pf = style.paragraph_format
        pf.line_spacing = lh
        pf.space_after = Pt(6)

        done_ch = 0

        for gi, g in enumerate(groups):
            if gi > 0:
                doc.add_section(WD_SECTION.NEW_PAGE)
            sec = doc.sections[-1]
            sec.page_width, sec.page_height = Mm(w), Mm(h)
            sec.top_margin, sec.bottom_margin = Mm(mt * 10), Mm(mb * 10)
            sec.left_margin, sec.right_margin = Mm(ml * 10), Mm(mr * 10)
            _set_columns(sec, columns)
            if show_header:
                _docx_header_text(sec, xml_safe(_header_label(g["chain"])))

            if g["emit_volume"]:
                vol_node = g["volume_node"]
                dir_title = xml_safe(vol_node["title"])
                if dir_title:
                    p = add_para()
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    p.paragraph_format.space_before = Pt(18)
                    p.paragraph_format.space_after = Pt(14)
                    r = p.add_run(dir_title)
                    r.bold = True
                    _run_font(r, font, size + 8)
                if g["volume_body"]:
                    vol_rel = g["volume_rel"]
                    _wait_chapter(lib, g["volume_body"], vol_rel, _tok(ctx))
                    renderer.render(parse_safe(g["volume_body"]),
                                    links=_docx_links(lib, vol_rel))

            for ch in g["chapters"]:
                _wait_chapter(lib, ch.body, ch.rel, _tok(ctx))
                p = add_para()
                p.paragraph_format.space_before = Pt(14)
                p.paragraph_format.space_after = Pt(6)
                name = ch.rel.rsplit("/", 1)[-1] if ch.rel else ""
                r = p.add_run(xml_safe(f"〔{name}〕 {ch.display_title}"))
                r.bold = True
                _run_font(r, font, size + 1)
                renderer.render(parse_safe(ch.body),
                                links=_docx_links(lib, ch.rel, ch.meta))
                done_ch += 1
                _emit(st, done_ch, ch.rel)

        if page_numbers:
            _add_page_numbers(doc)
        doc.save(str(target))
    finally:
        if n_submitted >= 0:
            _warm_report(ctx, lib, before_failed, n_submitted)


@only_as_group(kind=B.BUILTIN_CHAPTER, data=Chapter,
               msg="docx-render 需要 chapter bundle")
def _run_docx_render(group: BundleGroup[Chapter],
                     ctx: "ModuleContext[_DocxRenderParams]") -> Bundle[ExportItem]:
    chapters: list[Chapter] = [b.data for b in group.items]
    targets = (group.meta or {}).get("targets") or []
    groups = _group_by_volume(_lib(), chapters, targets)
    opts = dict(ctx.params)
    fname = f"{ctx.out_name}.docx"

    def write(target: Path) -> None:
        total = sum(len(g["chapters"]) for g in groups)
        with stage(ctx.progress, "渲染 DOCX", total=total) as st:
            _write_docx(_lib(), groups, opts, target, ctx=ctx, st=st)

    return Bundle(data=ExportItem(filename=fname, write=write),
                  meta={"kind": B.BUILTIN_EXPORTABLE})


DOCX_RENDER = Module(
    manifest=ModuleManifest(
        id="docx-render",
        name="Word 渲染",
        io={B.BUILTIN_CHAPTER: B.BUILTIN_EXPORTABLE},
        description="渲染 .docx（延迟写盘）",
        user_params=["font", "size_pt", "line_height", "columns",
                     "page_size", "margin_top_cm", "margin_bottom_cm",
                     "margin_left_cm", "margin_right_cm",
                     "header", "page_numbers",
                     "warm_images"],
        params=_DocxRenderParams,
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_docx_render,
)


# =========================================================================== #
# pdf-render
# =========================================================================== #

_PAGE_SIZES_MM = {"A4": (210, 297), "A5": (148, 210),
                  "B5": (176, 250), "16K": (185, 260)}


class _PdfRenderParams(TypedDict, total=False):
    # 字体候选值来自本机清单（examples_from）；路径 / 族名仍可用
    font: Annotated[str, Param(examples_from="get://fonts/local")]
    size_pt: Annotated[float, Param(default=12)]
    line_height: Annotated[float, Param(default=1.5)]
    page_size: Annotated[str, Param(enum=tuple(_PAGE_SIZES_MM), default="A4")]
    margin_top_cm: Annotated[float, Param(default=2.5)]
    margin_bottom_cm: Annotated[float, Param(default=2.5)]
    margin_left_cm: Annotated[float, Param(default=3.0)]
    margin_right_cm: Annotated[float, Param(default=2.5)]
    header: Annotated[bool, Param(default=True)]
    page_numbers: Annotated[bool, Param(default=True)]
    warm_images: Annotated[bool, Param(default=True)]

_FONT_CANDIDATES = {
    "宋体/明体 (AR PL UMing)": [
        ("AR PL UMing", "/usr/share/fonts/truetype/arphic/uming.ttc"),
        ("SimSun", "C:/Windows/Fonts/simsun.ttc"),
    ],
    "黑体 (Droid Sans Fallback)": [
        ("Droid Sans Fallback",
         "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf"),
        ("Microsoft YaHei", "C:/Windows/Fonts/msyh.ttc"),
    ],
    "楷体 (AR PL UKai)": [
        ("AR PL UKai", "/usr/share/fonts/truetype/arphic/ukai.ttc"),
        ("KaiTi", "C:/Windows/Fonts/simkai.ttf"),
    ],
    "内置宋体 (CID STSong-Light)": [("STSong-Light", "")],
    "内置黑体 (CID HeiseiKakuGo-W5)": [("HeiseiKakuGo-W5", "")],
}


def _esc(s: str) -> str:
    """HTML 文本转义（``&`` / ``<`` / ``>``；属性值由调用方自己加引号）。

    先过 ``xml_safe``：转义不处理控制字符，而 PDF / EPUB 的 HTML 要进
    XML 解析器。
    """
    return html.escape(xml_safe(s), quote=False)


def _resolve_pdf_font(font_key: str) -> tuple[str, str]:
    """font 选项 → ``(font-family, 字体文件)``。

    空值不是错误：**没指定字体就用 WeasyPrint 的默认字体**（``sans-serif``，
    不写死任何一个字体名）。指定时的取值顺序：
        1. 直接给 ``.ttf/.ttc/.otf`` 路径；
        2. 本机字体清单里的族名（导出面板的下拉就是它，见
           :mod:`lectora.components.resource.fonts`）；
        3. :data:`_FONT_CANDIDATES`（跨平台候选 + 两个无文件的 CID 内置）；
        4. 族名模糊匹配；都不中 → ``("sans-serif", "")``。
    """
    from lectora.components.resource.fonts import find_font_file

    key = (font_key or "").strip()
    if not key:
        return "sans-serif", ""
    if key.lower().endswith((".ttf", ".ttc", ".otf")):
        p = Path(key).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"字体文件不存在: {p}")
        return p.stem.replace(" ", ""), str(p)
    hit = find_font_file(key)               # 本机清单：族名 → 文件
    if hit is not None:
        return hit
    for family, path in _FONT_CANDIDATES.get(key, []):
        # path 为空 = CID 内置字体（PDF 标准 CJK 字体，本来就不需要文件）：
        # 显式指名时必须放行，否则这两个候选永远取不到。
        if not path or Path(path).is_file():
            return family, path
    lower = key.lower()
    for cands in _FONT_CANDIDATES.values():
        for family, path in cands:
            if not path:
                continue
            if (family.lower() in lower or lower in family.lower()) \
                    and Path(path).is_file():
                return family, path
    return "sans-serif", ""


def _css_for_pdf(opts: FreeDict, font_family: str, font_path: str) -> str:
    size = float(opts.get("size_pt", 12))
    lh = float(opts.get("line_height", 1.5))
    page = str(opts.get("page_size", "A4")).upper()
    mt = float(opts.get("margin_top_cm", 2.5))
    mb = float(opts.get("margin_bottom_cm", 2.5))
    ml = float(opts.get("margin_left_cm", 3.0))
    mr = float(opts.get("margin_right_cm", 2.5))
    show_header = bool(opts.get("header", True))
    page_numbers = bool(opts.get("page_numbers", True))
    w_mm, h_mm = _PAGE_SIZES_MM.get(page, _PAGE_SIZES_MM["A4"])
    font_face = ""
    if font_path:
        css_path = font_path.replace("\\", "/")
        font_face = (f'@font-face{{font-family:"{font_family}";'
                     f'src:url("file:///{css_path}");}}')
    header_block = ("@top-center{content:string(header-text);"
                    "font-size:9pt;color:#888;}" if show_header else "")
    footer_block = ("@bottom-center{content:counter(page);"
                    "font-size:8pt;color:#999;}" if page_numbers else "")
    return f"""
    {font_face}
    @page {{ size: {w_mm}mm {h_mm}mm;
             margin: {mt}cm {mr}cm {mb}cm {ml}cm;
             {header_block} {footer_block} }}
    body {{ font-family: "{font_family}", sans-serif;
            font-size: {size}pt; line-height: {lh}; color:#111; margin:0; }}
    h1.volume {{ string-set: header-text ""; font-size: {size + 8}pt;
                 text-align:center; margin:18pt 0 14pt; break-before: page; }}
    h2.chapter {{ font-size: {size + 1}pt; margin:14pt 0 6pt;
                  break-after: avoid; }}
    .page-header-source {{ string-set: header-text content();
                           height:0; overflow:hidden; display:block; }}
    p {{ margin:0 0 .9em; text-indent:2em; }}
    img {{ max-width:100%; height:auto; display:block; margin:.4em auto; }}
    """


#: ``os.add_dll_directory`` 的句柄：句柄被 GC 后目录会重新失效，必须留住。
_DLL_DIR_HANDLES: list[Any] = []

#: weasyprint 在 Windows 上要找的第一个 GTK DLL（用它的存在与否认目录）
_GTK_PROBE_DLL = "libgobject-2.0-0.dll"


def _prepare_weasyprint() -> tuple[str, ...]:
    """Windows：给 weasyprint 的 GTK DLL 登记搜索目录（**必须在 import 前**）。

    Python 3.8 起 Windows 的 DLL 依赖解析**不再看 PATH**（只认
    ``os.add_dll_directory`` 登记过的目录），于是 cffi 能从 PATH 找到
    ``libgobject-2.0-0.dll`` 本人、却找不到它依赖的 glib / intl / iconv →
    ``OSError: cannot load library '...': error 0x7e``。

    目录来源（依次）：

    1. ``WEASYPRINT_DLL_DIRECTORIES``（weasyprint 自己也认这个环境变量）；
    2. PATH 里**确实存在**该 DLL 的目录（装了 GTK runtime 但没设环境变量）。

    非 Windows 直接返回空元组。
    """
    if os.name != "nt" or not hasattr(os, "add_dll_directory"):
        return ()

    def _candidates() -> list[str]:
        env = str(os.environ.get("WEASYPRINT_DLL_DIRECTORIES") or "")
        found = [d.strip() for d in env.split(os.pathsep) if d.strip()]
        if found:
            return found
        return [d.strip() for d in str(os.environ.get("PATH") or "")
                .split(os.pathsep) if d.strip()]

    added: list[str] = []
    for d in _candidates():
        if not (Path(d) / _GTK_PROBE_DLL).is_file():
            continue
        try:
            _DLL_DIR_HANDLES.append(os.add_dll_directory(d))
            added.append(d)
        except OSError as e:                       # noqa: PERF203 —— 登记失败不致命
            _log.debug("add_dll_directory 失败 %s: %s", d, e)
    if added:
        _log.debug("weasyprint：已登记 GTK DLL 目录 %s", added)
    return tuple(added)


def _write_pdf(lib: "Library", groups: Sequence[VolumeGroup], opts: FreeDict,
               target: Path,
               ctx: Optional["ModuleContext"] = None,
               st: Optional[Stage] = None) -> None:
    """PDF 渲染：外层只负责收掉 GTK 从 C 层写进 stderr 的噪声。

    那几行 ``GLib-GIO-WARNING`` 绕开 Python 与 rich，会把进度条的排版撕开
    （接口细节见 :func:`lectora.utils.console.capture_foreign_stderr`）。
    """
    from lectora.utils.console import capture_foreign_stderr

    with capture_foreign_stderr():
        return _write_pdf_inner(lib, groups, opts, target, ctx, st)


def _write_pdf_inner(lib: "Library", groups: Sequence[VolumeGroup], opts: FreeDict,
                     target: Path, ctx: Optional["ModuleContext"] = None,
                     st: Optional[Stage] = None) -> None:
    _prepare_weasyprint()
    try:
        from weasyprint import CSS as WeasyCSS
        from weasyprint import HTML as WeasyHTML
        from weasyprint.text.fonts import FontConfiguration
    except OSError as e:                           # noqa: BLE001 —— GTK 没就位
        raise RuntimeError(
            "PDF 渲染需要 GTK 运行时（weasyprint 加载失败）："
            f"{e}；Windows 上请把环境变量 WEASYPRINT_DLL_DIRECTORIES 指向 "
            "GTK3 的 bin 目录（含 "
            f"{_GTK_PROBE_DLL}）") from e

    before_failed = lib.asset_store.failed_count
    n_submitted = _warm_submit(lib, groups, opts, _tok(ctx))
    warm_images = _warm_opts(opts)

    try:
        font_key = str(opts.get("font") or "")
        font_family, font_path = _resolve_pdf_font(font_key)

        done_ch = 0

        html_parts: list[str] = []
        for g in groups:
            header_text = _header_label(g["chain"])
            if header_text:
                html_parts.append(
                    f'<span class="page-header-source">'
                    f'{_esc(header_text)}</span>')

            if g["emit_volume"]:
                vol_node = g["volume_node"]
                dir_title = vol_node["title"]
                if dir_title:
                    html_parts.append(
                        f'<h1 class="volume">{_esc(dir_title)}</h1>')
                if g["volume_body"]:
                    vol_rel = g["volume_rel"]
                    _wait_chapter(lib, g["volume_body"], vol_rel, _tok(ctx))
                    html_parts.append(
                        lib.asset_store.render_markdown(
                            g["volume_body"], _tok(ctx),
                            allow_download=warm_images))

            for ch in g["chapters"]:
                _wait_chapter(lib, ch.body, ch.rel, _tok(ctx))
                name = ch.rel.rsplit("/", 1)[-1] if ch.rel else ""
                title = f"〔{name}〕 {ch.display_title}"
                html_parts.append(f'<h2 class="chapter">{_esc(title)}</h2>')
                html_parts.append(
                    lib.asset_store.render_markdown(
                        ch.body, _tok(ctx), allow_download=warm_images))
                done_ch += 1
                _emit(st, done_ch, ch.rel)

        # render 已输出 file:// 绝对 URL，weasyprint 直接读
        html_doc = ('<!DOCTYPE html><html lang="zh-CN"><head>'
                    '<meta charset="utf-8"/></head><body>'
                    + "".join(html_parts) + '</body></html>')
        project_root = lib.content_dir.parent
        css = _css_for_pdf(opts, font_family, font_path)
        fc = FontConfiguration()
        WeasyHTML(string=html_doc, base_url=str(project_root)).write_pdf(
            str(target),
            stylesheets=[WeasyCSS(string=css, font_config=fc)],
            font_config=fc,
        )
    finally:
        if n_submitted >= 0:
            _warm_report(ctx, lib, before_failed, n_submitted)


@only_as_group(kind=B.BUILTIN_CHAPTER, data=Chapter,
               msg="pdf-render 需要 chapter bundle")
def _run_pdf_render(group: BundleGroup[Chapter],
                    ctx: "ModuleContext[_PdfRenderParams]") -> Bundle[ExportItem]:
    chapters: list[Chapter] = [b.data for b in group.items]
    targets = (group.meta or {}).get("targets") or []
    groups = _group_by_volume(_lib(), chapters, targets)
    opts = dict(ctx.params)
    fname = f"{ctx.out_name}.pdf"

    def write(target: Path) -> None:
        total = sum(len(g["chapters"]) for g in groups)
        with stage(ctx.progress, "渲染 PDF", total=total) as st:
            _write_pdf(_lib(), groups, opts, target, ctx=ctx, st=st)

    return Bundle(data=ExportItem(filename=fname, write=write),
                  meta={"kind": B.BUILTIN_EXPORTABLE})


PDF_RENDER = Module(
    manifest=ModuleManifest(
        id="pdf-render",
        name="PDF 渲染",
        io={B.BUILTIN_CHAPTER: B.BUILTIN_EXPORTABLE},
        description="渲染 .pdf（延迟写盘）",
        user_params=["font", "size_pt", "line_height", "page_size",
                     "margin_top_cm", "margin_bottom_cm",
                     "margin_left_cm", "margin_right_cm",
                     "header", "page_numbers",
                     "warm_images"],
        params=_PdfRenderParams,
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_pdf_render,
)


# =========================================================================== #
# epub-render
# =========================================================================== #

def _section_item(epub: Any, *, title: str, html: str, heading: str,
                  css_class: str, file_name: str) -> Any:
    """把「标题 + 正文 HTML」封装成一节 xhtml；卷用 h1、章用 h2。"""
    item = epub.EpubHtml(title=title, file_name=file_name, lang="zh")
    item.content = (f'<section class="{css_class}">\n'
                    + f'<{heading}>{_esc(title)}</{heading}>\n'
                    + html + '\n</section>')
    return item


def _write_epub(lib: "Library", groups: Sequence[VolumeGroup], opts: FreeDict,
                target: Path,
                ctx: Optional["ModuleContext"] = None,
                st: Optional[Stage] = None) -> None:
    import html as _html
    import re
    import uuid as _uuid

    from ebooklib import epub

    def _file_url_to_path(url: str) -> Optional[Path]:
        """``file:///abs/path`` → ``Path``；非 file:// → ``None``。"""
        from urllib.parse import urlparse
        from urllib.request import url2pathname
        if not url.startswith("file://"):
            return None
        try:
            p = urlparse(url)
        except ValueError:
            return None
        return Path(url2pathname(p.path))

    IMG_DIR = "images"
    CSS = ("body{margin:1.5em 1em;line-height:1.7;}"
           "h1.volume{font-size:1.6em;text-align:center;margin:1.2em 0 .8em;}"
           "h2{font-size:1.15em;margin:1.2em 0 .5em;color:#333;}"
           "img{max-width:100%;height:auto;margin:.4em 0;}"
           "p{margin:.5em 0;text-align:justify;}")
    MIME = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
            "gif": "image/gif", "webp": "image/webp", "svg": "image/svg+xml",
            "bmp": "image/bmp", "ico": "image/x-icon"}

    before_failed = lib.asset_store.failed_count
    n_submitted = _warm_submit(lib, groups, opts, _tok(ctx))
    warm_images = _warm_opts(opts)

    try:
        root_idx = lib.content_dir / "_index.md"
        root_meta = {}
        try:
            from lectora.components.content.frontmatter import \
                parse_front_matter
            if root_idx.is_file():
                root_meta = parse_front_matter(
                    root_idx.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            root_meta = {}
        book_title = xml_safe(root_meta.get("title", "") or "电子书")

        book = epub.EpubBook()
        book.set_identifier("urn:uuid:" + str(_uuid.uuid4()))
        book.set_title(book_title)
        book.set_language("zh")
        book.add_author("临高启明本地阅读器")

        images: dict[str, Path] = {}
        chapters_out: list[Any] = []
        idx = 0
        done = 0

        def rewrite_images(html_text: str) -> str:
            """``<img src="file:///...">`` → 抽取本地文件写进 EPUB。

            通过 ``AssetStore`` 反查 ``file://`` 对应的 Asset（用 src 直接
            调 local——file:// 已在 ``AssetStore.local`` 里被忽略，此处只
            做 URL 解析 + 字节读取）。
            """
            def repl(m: "re.Match[str]") -> str:
                tag = m.group(0)
                sm = re.search(r'src="([^"]+)"', tag)
                if not sm:
                    return tag
                src = _html.unescape(sm.group(1))
                path = _file_url_to_path(src)
                if path is None or not path.is_file():
                    return tag
                ext = path.suffix.lower()
                name = "i_" + short_digest(src, 12) + ext
                images.setdefault(name, path)
                return tag.replace(sm.group(1), f"{IMG_DIR}/{name}")
            return re.sub(r"<img[^>]*>", repl, html_text)

        for g in groups:
            if g["emit_volume"] and g["volume_body"]:
                vol_node = g["volume_node"]
                vol_rel = g["volume_rel"]
                vol_title = xml_safe(vol_node["title"] or "前言")
                _wait_chapter(lib, g["volume_body"], vol_rel, _tok(ctx))
                vol_html = lib.asset_store.render_markdown(
                    g["volume_body"], _tok(ctx),
                    allow_download=warm_images)
                vol_html = rewrite_images(vol_html)
                chapters_out.append(_section_item(
                    epub, title=vol_title, html=vol_html,
                    heading="h1", css_class="volume",
                    file_name=f"volume_{idx:04d}.xhtml"))
                idx += 1

            for ch in g["chapters"]:
                ch.parse()
                _wait_chapter(lib, ch.body, ch.rel, _tok(ctx))
                html = lib.asset_store.render_markdown(
                    ch.body, _tok(ctx), allow_download=warm_images)
                html = rewrite_images(html)
                ch_title = xml_safe(
                    f"〔{ch.rel.rsplit('/', 1)[-1] if ch.rel else ''}〕 "
                    f"{ch.display_title}")
                chapters_out.append(_section_item(
                    epub, title=ch_title, html=html,
                    heading="h2", css_class="chapter",
                    file_name=f"part_{idx:04d}.xhtml"))
                idx += 1
                done += 1
                _emit(st, done, ch.rel)

        for e in chapters_out:
            book.add_item(e)
        for name, f in images.items():
            try:
                data = f.read_bytes()
            except OSError:
                continue
            ext = Path(name).suffix.lower().lstrip(".")
            book.add_item(epub.EpubItem(
                uid=f"img_{name}", file_name=f"{IMG_DIR}/{name}",
                media_type=MIME.get(ext, "application/octet-stream"),
                content=data))
        book.add_item(epub.EpubItem(
            uid="style_nav", file_name="style/nav.css",
            media_type="text/css", content=CSS))
        book.toc = list(chapters_out)
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.spine = ["nav"] + chapters_out
        epub.write_epub(str(target), book, {})
    finally:
        if n_submitted >= 0:
            _warm_report(ctx, lib, before_failed, n_submitted)


@only_as_group(kind=B.BUILTIN_CHAPTER, data=Chapter,
               msg="epub-render 需要 chapter bundle")
def _run_epub_render(group: BundleGroup[Chapter],
                     ctx: "ModuleContext[_EpubRenderParams]") -> Bundle[ExportItem]:
    chapters: list[Chapter] = [b.data for b in group.items]
    targets = (group.meta or {}).get("targets") or []
    groups = _group_by_volume(_lib(), chapters, targets)
    opts = dict(ctx.params)
    fname = f"{ctx.out_name}.epub"

    def write(target: Path) -> None:
        total = sum(len(g["chapters"]) for g in groups)
        with stage(ctx.progress, "渲染 EPUB", total=total) as st:
            _write_epub(_lib(), groups, opts, target, ctx=ctx, st=st)

    return Bundle(data=ExportItem(filename=fname, write=write),
                  meta={"kind": B.BUILTIN_EXPORTABLE})


class _EpubRenderParams(TypedDict, total=False):
    warm_images: Annotated[bool, Param(default=True)]


EPUB_RENDER = Module(
    manifest=ModuleManifest(
        id="epub-render",
        name="EPUB 渲染",
        io={B.BUILTIN_CHAPTER: B.BUILTIN_EXPORTABLE},
        description="渲染 .epub（延迟写盘）",
        user_params=["warm_images"],
        params=_EpubRenderParams,
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_epub_render,
)


__all__ = ["DOCX_RENDER", "PDF_RENDER", "EPUB_RENDER", "TXT_RENDER"]