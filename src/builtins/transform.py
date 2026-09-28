# -*- coding: utf-8 -*-
"""内置 source：transform 类（process-html / create-placeholder）。

统一输出 ``builtin:chapters``（data: list[Chapter]）。

注：``pick-halu`` 已迁移到插件 ``lgqm.halu.lu``，改名为 ``pick-content``。
placeholder pipeline 文件位置：``data/lock/pipeline-{hash}.json``。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Iterator, Optional

from ..core import types as B
from ..core.console import Progress, get_logger
from ..core.retry import RetryPolicy
from ..core.types import Bundle, Chapter
from ..module.module import Module, ModuleManifest
from ..security import TokenLike

_log = get_logger("builtins.transform")

# =========================================================================== #
# 进度节流工具
# =========================================================================== #

_PROGRESS_TICK_SEC = 0.05   # 进度上报最小间隔（秒）；与 rich 30fps 对齐


class _Tick:
    """按时间节流的上报器：每 _PROGRESS_TICK_SEC 秒最多上报一次，最后一条强制。"""

    __slots__ = ("_last", "_phase", "_total")

    def __init__(self, phase: str, total: int) -> None:
        self._last = 0.0
        self._phase = phase
        self._total = total

    def emit(self, ctx, done: int, current: str = "",
             force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last) < _PROGRESS_TICK_SEC:
            return
        self._last = now
        ctx.progress(Progress(phase=self._phase, done=done,
                              total=self._total, current=current))


# =========================================================================== #
# process-html
# =========================================================================== #

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_tags(s: str) -> str:
    import html as _html
    s = _TAG_RE.sub("", s)
    s = s.replace("&nbsp;", " ").replace("\u00a0", " ")
    return _html.unescape(s).strip()


def _yaml_quote(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


class _Html2Md:
    """极简 HTML→MD。内联以避免再拆文件。"""
    _SKIP = {"script", "style", "table", "figure", "figcaption",
             "noscript", "iframe", "nav"}

    def __init__(self):
        self.parts: list[str] = []
        self._skip = 0
        self._toc_depth = 0
        self._link_href: Optional[str] = None
        self._link_buf: list[str] = []
        self._parser = _make_parser(self)

    def feed(self, text: str) -> None:
        self._parser.feed(text)

    def result(self) -> str:
        s = "".join(self.parts)
        return re.sub(r"\n{3,}", "\n\n", s).strip()


def _make_parser(outer: "_Html2Md"):
    """构造 HTMLParser；用闭包捕获 outer，避免 self 参数冲突。"""
    from html.parser import HTMLParser

    class _P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)

        def handle_starttag(self, tag, attrs):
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

        def handle_endtag(self, tag):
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

        def handle_data(self, data):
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
        t = _strip_tags(m.group(1)).strip()
        if t:
            return t
    m = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.DOTALL)
    if m:
        t = _strip_tags(m.group(1)).strip()
        if t:
            return t
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.DOTALL)
    if m:
        t = _strip_tags(m.group(1)).strip()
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


def _ph_load_meta(folder: Path) -> dict:
    f = folder / "meta.json"
    if not f.is_file():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return {}


# --- 统一构造：所有路径都经过这里加 front matter --- #

def _join_rel(prefix: str, name: str) -> str:
    """拼接 rel 片段。

    ``prefix`` 可能含尾部 "/"（如 "0001/"），此处先去除，避免拼出
    ``"0001//0001"`` 这种中间双斜杠——虽然 VFS._norm 会兜底，但会污染
    中间数据（Chapter.rel、日志等）。
    """
    p = prefix.rstrip("/")
    return f"{p}/{name}" if p else name


def _chapter(rel: str, fm: dict, body: str,
             is_volume: bool = False) -> Chapter:
    lines = ["---"]
    for k, v in fm.items():
        lines.append(f"{k}: {_yaml_quote(v)}")
    lines.append("---")
    lines.append("")
    raw = "\n".join(lines) + "\n" + (body or "").rstrip("\n") + "\n"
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


def _run_process_html(bundle, ctx):
    if bundle is None or not isinstance(bundle.data, Path):
        raise RuntimeError("process-html 需要 directories bundle（data 为 Path）")
    root = bundle.data
    split_on = str(ctx.params.get("split_on") or "").lower()
    min_sections = max(1, int(ctx.params.get("min_sections") or 3))
    pages = sorted(root.rglob("page.html"))
    if not pages:
        raise RuntimeError("未找到 page.html")
    total = len(pages)
    multi_page = total > 1
    chapters: list[Chapter] = []
    tick = _Tick("convert", total)

    for idx, page in enumerate(pages, 1):
        text = page.read_text(encoding="utf-8")
        md = _html_to_md(_ph_extract_body(text))
        if not md:
            tick.emit(ctx, idx, "", force=(idx == total))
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
                meta = _ph_load_meta(page.parent)
                if not meta.get("title") and page_title:
                    meta["title"] = page_title
                fm = {"title": meta.get("title") or page_title}
                if meta.get("author"):
                    fm["author"] = str(meta["author"])
                chapters.append(_chapter(
                    page_rel, fm, _ph_index_body(intro, sections),
                    is_volume=True))
            else:
                flat = (f"{prefix}0001".rstrip("/") if multi_page else "")
                fm = {"title": page_title}
                chapters.append(_chapter(flat, fm, md))
        else:
            flat = (f"{prefix}0001".rstrip("/") if multi_page else "")
            fm = {"title": page_title}
            chapters.append(_chapter(flat, fm, md))

        tick.emit(ctx, idx, f"{idx:04d}", force=(idx == total))

    tick.emit(ctx, total, "", force=True)

    return Bundle(data=chapters, meta={"kind": B.BUILTIN_CHAPTERS,
                                       "n_md": len(chapters)})


PROCESS_HTML = Module(
    manifest=ModuleManifest(
        name="process-html",
        io={B.BUILTIN_DIRECTORIES: B.BUILTIN_CHAPTERS},
        description="HTML 转 Markdown；可按标题层级切分为多章",
        params_schema={
            "properties": {
                "split_on":     {"type": "string"},
                "min_sections": {"type": "integer"},
                "retry":        {"type": "object"},
            },
        },
        supports_parallel=True,
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_process_html,
)


# =========================================================================== #
# create-placeholder
# =========================================================================== #

_TAG_KEYS = ("status", "promoted", "award")
# pipeline 文件相对 data/ 的路径前缀
_PH_REL_PREFIX = "lock"


def _cp_yaml_value(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    if (s == "" or s.strip() != s
            or any(c in s for c in ':#{}[]&*!|>\'"%@`,\n\r\t')
            or s.startswith("-") or s.startswith("?")):
        return _yaml_quote(s)
    return s


def _cp_resolve_url(link: str, wiki_base: str) -> str:
    if not link:
        return ""
    if link.startswith(("http://", "https://", "//")):
        return link
    if link.startswith("/"):
        return wiki_base.rstrip("/") + link
    return urllib.parse.urljoin(wiki_base.rstrip("/") + "/", link)


def _cp_render(rec: dict, pipeline_rel: str) -> str:
    title = str(rec.get("title") or "").strip() or "未命名"
    author = str(rec.get("author") or "").strip()
    link = str(rec.get("link") or "")
    wiki_base = str(rec.get("wiki_base") or "").rstrip("/")
    lines = ["---", f"title: {_yaml_quote(title)}"]
    if author:
        lines.append(f"author: {_yaml_quote(author)}")
    lines.append("tags:")
    tags = ["同人"]
    for k in _TAG_KEYS:
        v = str(rec.get(k) or "").strip()
        if v and v not in tags:
            tags.append(v)
    for t in tags:
        lines.append(f"- {t}")
    lines.append(f"pipeline: {_yaml_quote(pipeline_rel)}")
    if link:
        lines.append("pipeline_params:")
        lines.append("  0:")
        lines.append(f"    url: {_cp_yaml_value(_cp_resolve_url(link, wiki_base))}")
    lines.append("---")
    lines.append("")
    lines.append("| 字段 | 内容 |")
    lines.append("| --- | --- |")
    for k, label in (("author", "作者"), ("keywords", "内容关键词"),
                     ("regions", "主要涉及"), ("start", "起更时间"),
                     ("updated", "最近更新"), ("status", "状态"),
                     ("promoted", "转正状态"), ("words", "字数(千字)"),
                     ("award", "获得奖项")):
        lines.append(f"| {label} | {rec.get(k) or '—'} |")
    lines.append("")
    if link and wiki_base:
        lines.append(f"原文链接：<{_cp_resolve_url(link, wiki_base)}>")
        lines.append("")
        lines.append("*（正文将在首次打开时自动抓取并缓存到本地）*")
        lines.append("")
    return "\n".join(lines)


def _sub_token(ctx, sub_pipeline: list, ph_name: str) -> Optional[TokenLike]:
    """给这条 sub_pipeline 派生一个最小权限 persistent token。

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
        from ..pipeline.steps import (build_steps, derive_pipeline_token,
                                      required_uri_permissions)
        steps = build_steps(sub_pipeline)
    except Exception as e:                      # noqa: BLE001（尽力而为）
        _log.warning("sub_pipeline 解析失败，跳过 token 派生: %s", e)
        return None
    permissions = required_uri_permissions(steps, ctx.source_ns, ctx.source_name)
    if not permissions:
        return None
    return derive_pipeline_token(
        ctx.access_token, permissions,
        zone=f"pipelines/{Path(ph_name).stem}", note="placeholder pipeline")


def _run_create_placeholder(bundle, ctx):
    if bundle is None or not isinstance(bundle.data, list):
        raise RuntimeError("create-placeholder 需要 paths bundle")
    items: list[dict] = bundle.data
    sub_pipeline = ctx.params.get("sub_pipeline")
    if not isinstance(sub_pipeline, list) or not sub_pipeline:
        raise ValueError("create-placeholder 需要 sub_pipeline")
    if ctx.lock_dir is None:
        raise RuntimeError("create-placeholder 需要 ctx.lock_dir")

    ph_dir = Path(ctx.lock_dir)
    ph_dir.mkdir(parents=True, exist_ok=True)

    template_json = json.dumps(sub_pipeline, ensure_ascii=False,
                               sort_keys=True, indent=2)
    digest = hashlib.sha256(template_json.encode("utf-8")).hexdigest()[:16]
    ph_name = f"pipeline-{digest}.json"
    ph_file = ph_dir / ph_name
    if not ph_file.is_file():
        token = _sub_token(ctx, sub_pipeline, ph_name)
        try:
            from ..pipeline.steps import write_pipeline_file
            write_pipeline_file(ph_file, sub_pipeline, token)
        except OSError:
            pass

    # 章节 front matter 里存**相对 data/ 的路径**
    pipeline_rel = f"{_PH_REL_PREFIX}/{ph_name}"

    total = len(items)
    chapters: list[Chapter] = []
    used_stems: set = set()
    tick = _Tick("convert", total)

    for idx, rec in enumerate(items, 1):
        if isinstance(rec, str):
            rec = {"link": rec}
        seq = str(rec.get("seq") or "").strip()
        base = seq.zfill(4) if seq.isdigit() else f"{idx:04d}"
        stem = base
        n = 1
        while stem in used_stems:
            n += 1
            stem = f"{base}_{n}"
        used_stems.add(stem)
        content = _cp_render(rec, pipeline_rel)
        chapters.append(Chapter.from_raw(stem, content))
        tick.emit(ctx, idx, stem, force=(idx == total))

    tick.emit(ctx, total, "", force=True)

    return Bundle(data=chapters, meta={"kind": B.BUILTIN_CHAPTERS,
                                       "n_md": len(chapters),
                                       "pipeline_rel": pipeline_rel})


CREATE_PLACEHOLDER = Module(
    manifest=ModuleManifest(
        name="create-placeholder",
        io={B.BUILTIN_PATHS: B.BUILTIN_CHAPTERS},
        description="把每条链接保存为占位符 md",
        params_schema={
            "required": ["sub_pipeline"],
            "properties": {
                "sub_pipeline": {"type": "array"},
                "retry":        {"type": "object"},
            },
        },
        supports_parallel=True,
        retry=RetryPolicy(max_times=1, delay=0.0),
    ),
    run=_run_create_placeholder,
)


__all__ = ["PROCESS_HTML", "CREATE_PLACEHOLDER"]