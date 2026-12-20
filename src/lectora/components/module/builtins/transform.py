# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置 source：transform 类（process-html / create-placeholder）。

统一输出 ``builtin:chapter`` 组（每项一个 Chapter）。

placeholder pipeline 文件位置：``data/lock/pipeline-{hash}.json``。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, TypedDict

from lectora.utils.console import get_logger, stage
from lectora.components.content.frontmatter import front_matter
from lectora.components.content.model import Chapter
from lectora.utils.text import short_digest, strip_tags
from .. import bundle as B
from ..bundle import Bundle, BundleGroup
from ..context import ModuleContext
from ..module import Module, ModuleManifest
from ..policy import ParallelPolicy, RetryPolicy
from lectora.components.config.contracts import PipelineStepRaw
from lectora.components.pipeline.guards import only_as_group
from lectora.typecheck import FreeDict
from lectora.components.security import TokenLike

if TYPE_CHECKING:
    from html.parser import HTMLParser

_log = get_logger("builtins.transform")

# =========================================================================== #
# process-html
# =========================================================================== #

class _Html2Md:
    """极简 HTML→MD。内联以避免再拆文件。"""
    _SKIP = {"script", "style", "table", "figure", "figcaption",
             "noscript", "iframe", "nav"}

    def __init__(self) -> None:
        self.parts: list[str] = []
        self._skip: int = 0
        self._toc_depth: int = 0
        self._link_href: Optional[str] = None
        self._link_buf: list[str] = []
        self._parser: "HTMLParser" = _make_parser(self)

    def feed(self, text: str) -> None:
        self._parser.feed(text)

    def result(self) -> str:
        s = "".join(self.parts)
        return re.sub(r"\n{3,}", "\n\n", s).strip()


def _make_parser(outer: "_Html2Md") -> "HTMLParser":
    """构造 HTMLParser；用闭包捕获 outer，避免 self 参数冲突。"""
    from html.parser import HTMLParser

    class _P(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)

        def handle_starttag(
                self, tag: str,
                attrs: list[tuple[str, Optional[str]]]) -> None:
            a = dict(attrs)
            if outer._toc_depth:
                if tag == "div":
                    outer._toc_depth += 1
                return
            if tag == "div" and (a.get("id") == "toc"
                                 or "toc" in (a.get("class") or "")):
                outer._toc_depth = 1
                return
            if tag in _Html2Md._SKIP:
                outer._skip += 1
                return
            if outer._skip:
                return
            if tag == "a":
                outer._link_href = a.get("href") or ""
                outer._link_buf = []
            elif tag == "img":
                outer.parts.append(
                    f"![{a.get('alt') or ''}]({a.get('src') or ''})\n")
            elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                outer.parts.append("\n" + "#" * int(tag[1]) + " ")
            elif tag == "li":
                outer.parts.append("\n- ")
            elif tag == "br":
                outer.parts.append("\n")
            elif tag in ("p", "div", "tr"):
                outer.parts.append("\n")
            elif tag in ("b", "strong"):
                outer.parts.append("**")
            elif tag in ("i", "em"):
                outer.parts.append("*")

        def handle_endtag(self, tag: str) -> None:
            if outer._toc_depth:
                if tag == "div":
                    outer._toc_depth -= 1
                return
            if tag in _Html2Md._SKIP:
                outer._skip = max(0, outer._skip - 1)
                return
            if outer._skip:
                return
            if tag == "a" and outer._link_href is not None:
                text = "".join(outer._link_buf).strip()
                if text:
                    outer.parts.append(f"[{text}]({outer._link_href})")
                outer._link_href = None
                outer._link_buf = []
            elif tag in ("b", "strong"):
                outer.parts.append("**")
            elif tag in ("i", "em"):
                outer.parts.append("*")
            elif tag in ("p", "div", "h1", "h2", "h3", "h4", "h5",
                         "h6", "li", "tr"):
                outer.parts.append("\n")

        def handle_data(self, data: str) -> None:
            if outer._toc_depth or outer._skip:
                return
            if outer._link_href is not None:
                outer._link_buf.append(data)
            else:
                outer.parts.append(data)

    return _P()


def _html_to_md(html_text: str) -> str:
    conv = _Html2Md()
    conv.feed(html_text)
    return conv.result()


def _ph_extract_body(page: str) -> str:
    m = re.search(r'<div[^>]*class="[^"]*mw-parser-output[^"]*"[^>]*>',
                  page, re.DOTALL | re.IGNORECASE)
    if m:
        body = page[m.end():]
    else:
        h1 = re.search(r"<h1[^>]*>.*?</h1>", page, re.DOTALL)
        body = page[h1.end():] if h1 else page
    for pat in (r'<div[^>]*class="[^"]*catlinks[^"]*"',
                r'<div[^>]*class="[^"]*printfooter[^"]*"',
                r'<!--\s*NewPP'):
        em = re.search(pat, body, re.IGNORECASE)
        if em:
            body = body[:em.start()]
    return body


def _ph_extract_title(page: str) -> str:
    m = re.search(r'<h1[^>]*class="[^"]*firstHeading[^"]*"[^>]*>(.*?)</h1>',
                  page, re.DOTALL | re.IGNORECASE)
    if m:
        t = strip_tags(m.group(1)).strip()
        if t:
            return t
    m = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.DOTALL)
    if m:
        t = strip_tags(m.group(1)).strip()
        if t:
            return t
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.DOTALL)
    if m:
        t = strip_tags(m.group(1)).strip()
        for sep in (" - ", " – ", " | ", " — ", " · "):
            if sep in t:
                t = t.split(sep)[0].strip()
                break
        return t
    return ""


def _ph_split_h2(md: str) -> tuple[str, list[tuple[str, str]]]:
    intro_lines: list[str] = []
    sections: list[tuple[str, str]] = []
    cur_title: Optional[str] = None
    cur: list[str] = []
    pat = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
    for line in md.split("\n"):
        m = pat.match(line)
        if m:
            if cur_title is not None:
                sections.append((cur_title, "\n".join(cur).strip()))
            cur_title = m.group(1).strip()
            cur = []
        elif cur_title is not None:
            cur.append(line)
        else:
            intro_lines.append(line)
    if cur_title is not None:
        sections.append((cur_title, "\n".join(cur).strip()))
    return "\n".join(intro_lines).strip(), sections


def _page_meta(item: Bundle, root: Path, page: Path) -> FreeDict:
    """取当前页的抓取元数据：键是页目录相对根目录的路径（单页为 ``""``）。

    抓取与转换之间只隔几步模块调用，元数据挂在该目录的 ``Bundle.meta`` 上
    随数据流转即可，落盘中转只会多一处需要清理的状态。
    """
    pages = item.meta.get("pages") if item.meta else None
    if not isinstance(pages, dict):
        return {}
    try:
        rel = page.parent.relative_to(root).as_posix()
    except ValueError:
        return {}
    got = pages.get("" if rel == "." else rel)
    return got if isinstance(got, dict) else {}


# --- 统一构造：所有路径都经过这里加 front matter --- #

def _join_rel(prefix: str, name: str) -> str:
    """拼接 rel 片段。

    ``prefix`` 可能含尾部 "/"（如 "0001/"），此处先去除，避免拼出
    ``"0001//0001"`` 这种中间双斜杠——虽然 VFS._norm 会兜底，但会污染
    中间数据（Chapter.rel、日志等）。
    """
    p = prefix.rstrip("/")
    return f"{p}/{name}" if p else name


def _chapter(rel: str, fm: FreeDict, body: str,
             is_volume: bool = False) -> Chapter:
    raw = front_matter(fm) + "\n" + (body or "").rstrip("\n") + "\n"
    return Chapter.from_raw(rel, raw, is_volume=is_volume)


def _ph_index_body(intro: str, sections: list[tuple[str, str]]) -> str:
    lines: list[str] = []
    if intro:
        lines.append(intro.rstrip())
        lines.append("")
    lines.append("## 目录")
    lines.append("")
    for i, (t, _) in enumerate(sections, 1):
        lines.append(f"{i}. {t}")
    return "\n".join(lines) + "\n"


@only_as_group(kind=B.BUILTIN_DIRECTORY)
def _run_process_html(group: BundleGroup[Path],
                      ctx: ModuleContext[_ProcessHtmlParams]) -> BundleGroup:
    split_on = str(ctx.params.get("split_on") or "").lower()
    min_sections = max(1, int(ctx.params.get("min_sections") or 3))
    per_root: list[tuple[Bundle, Path, list[Path]]] = []
    for item in group.items:
        root = item.data
        if not root.is_dir():
            raise RuntimeError("process-html 需要 directory 组（data 为目录）")
        per_root.append((item, root, sorted(root.rglob("page.html"))))
    total = sum(len(pages) for _, _, pages in per_root)
    if not total:
        raise RuntimeError("未找到 page.html")
    chapters: list[Chapter] = []
    done = 0

    with stage(ctx.progress, "转换页面", total=total) as st:
        for item, root, pages in per_root:
            multi_page = len(pages) > 1
            for idx, page in enumerate(pages, 1):
                text = page.read_text(encoding="utf-8")
                md = _html_to_md(_ph_extract_body(text))
                done += 1
                if not md:
                    st.update(done=done)
                    continue

                prefix = f"{idx:04d}/" if multi_page else ""
                page_rel = prefix.rstrip("/")
                page_title = _ph_extract_title(text) or "正文"

                if split_on == "h2":
                    intro, sections = _ph_split_h2(md)
                    if len(sections) >= min_sections:
                        for j, (sec_title, body) in enumerate(sections, 1):
                            fm = {"title": sec_title}
                            chapters.append(_chapter(
                                _join_rel(prefix, f"{j:04d}"), fm, body))
                        meta = _page_meta(item, root, page)
                        fm = {"title": meta.get("title") or page_title}
                        author = meta.get("author")
                        if author:
                            fm["author"] = str(author)
                        chapters.append(_chapter(
                            page_rel, fm, _ph_index_body(intro, sections),
                            is_volume=True))
                    else:
                        flat = (f"{prefix}0001".rstrip("/")
                                if multi_page else "")
                        fm = {"title": page_title}
                        chapters.append(_chapter(flat, fm, md))
                else:
                    flat = (f"{prefix}0001".rstrip("/") if multi_page else "")
                    fm = {"title": page_title}
                    chapters.append(_chapter(flat, fm, md))

                st.update(done=done, current=f"{done:04d}")

    return BundleGroup(
        items=[Bundle(data=ch, meta={"kind": B.BUILTIN_CHAPTER})
               for ch in chapters],
        meta={"kind": B.BUILTIN_CHAPTER, "n_md": len(chapters)},
    )


class _ProcessHtmlParams(TypedDict, total=False):
    split_on: str
    min_sections: int
    retry: FreeDict


PROCESS_HTML = Module(
    manifest=ModuleManifest(
        id="process-html",
        name="转 Markdown",
        io={B.BUILTIN_DIRECTORY: B.BUILTIN_CHAPTER},
        description="HTML 转 Markdown；可按标题层级切分为多章",
        params=_ProcessHtmlParams,
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_process_html,
)


# =========================================================================== #
# create-placeholder
# =========================================================================== #

# pipeline 文件相对 data/ 的路径前缀
_PH_REL_PREFIX = "lock"


def _ph_write_pipeline(ctx: ModuleContext, pipeline: list[PipelineStepRaw],
                       ph_dir: Path) -> str:
    """把一条 pipeline 定义落成 ``lock/pipeline-<hash>.json``，返回相对 data/ 的路径。

    hash 取自定义本身，同一定义天然共用一个文件与一份 token；写入与凭证派生
    都只能在这里做 —— 插件拿不到 ``lock_dir``。
    """
    template_json = json.dumps(pipeline, ensure_ascii=False,
                               sort_keys=True, indent=2)
    name = f"pipeline-{short_digest(template_json)}.json"
    ph_file = ph_dir / name
    if not ph_file.is_file():
        token = _sub_token(ctx, pipeline, name)
        try:
            from lectora.components.pipeline.steps import write_pipeline_file
            write_pipeline_file(ph_file, pipeline, token)
        except OSError:
            pass
    return f"{_PH_REL_PREFIX}/{name}"


def _sub_token(ctx: ModuleContext, pipeline: list[PipelineStepRaw],
               ph_name: str) -> Optional[TokenLike]:
    """给这条 pipeline 派生一个最小权限 persistent token。

    - 权限来源 = 各步骤 ``manifest.uri_permissions`` 的并集（``{ns}`` /
      ``{name}`` 换成当前源）；全空 → 不派生（老形态，无凭证）；
    - 父 token = **当前调用方**的 ``ctx.access_token``；派生只能取其
      已授权的子集（``SecurityManager.granted_subset``）；
    - 占位符是延迟执行的：写进去的 token 就是这条 pipeline 自己的凭证，
      由 ``run_subpipeline`` 取回注入 ModuleContext。
    """
    if not ctx.access_token:
        return None
    try:
        from lectora.components.pipeline.steps import (build_steps, derive_pipeline_token,
                                      required_uri_permissions)
        steps = build_steps(pipeline)
    except Exception as e:                      # noqa: BLE001（尽力而为）
        _log.warning("pipeline 解析失败，跳过 token 派生: %s", e)
        return None
    permissions = required_uri_permissions(steps, ctx.source_ns, ctx.source_name)
    if not permissions:
        return None
    return derive_pipeline_token(
        ctx.access_token, permissions,
        note=f"placeholder pipeline {Path(ph_name).stem}")


@only_as_group(kind=B.BUILTIN_PLACEHOLDER_META, data=dict)
def _run_create_placeholder(group: BundleGroup[FreeDict],
                            ctx: ModuleContext) -> BundleGroup:
    if ctx.lock_dir is None:
        raise RuntimeError("create-placeholder 需要 ctx.lock_dir")

    ph_dir = Path(ctx.lock_dir)
    ph_dir.mkdir(parents=True, exist_ok=True)

    items: list[FreeDict] = [b.data for b in group.items]
    chapters: list[Chapter] = []

    with stage(ctx.progress, "生成占位符", total=len(items)) as st:
        for idx, item in enumerate(items, 1):
            pipeline = item.get("pipeline")
            if not isinstance(pipeline, list) or not pipeline:
                raise RuntimeError(f"第 {idx} 项缺 pipeline")
            ch = item.get("chapter")
            if not isinstance(ch, Chapter):
                raise RuntimeError(f"第 {idx} 项缺 chapter")

            ch.parse()
            ch.meta["pipeline"] = _ph_write_pipeline(ctx, pipeline, ph_dir)
            param = item.get("param")
            if isinstance(param, dict) and param:
                ch.meta["pipeline_params"] = param
            chapters.append(ch)
            st.update(done=idx, current=ch.rel)

    return BundleGroup(
        items=[Bundle(data=ch, meta={"kind": B.BUILTIN_CHAPTER})
               for ch in chapters],
        meta={"kind": B.BUILTIN_CHAPTER, "n_md": len(chapters)},
    )


CREATE_PLACEHOLDER = Module(
    manifest=ModuleManifest(
        id="create-placeholder",
        name="建占位符",
        io={B.BUILTIN_PLACEHOLDER_META: B.BUILTIN_CHAPTER},
        description="把占位符 pipeline 挂到章节上（不处理正文）",
        parallel=ParallelPolicy(mode="raw"),
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_create_placeholder,
)


__all__ = ["PROCESS_HTML", "CREATE_PLACEHOLDER"]