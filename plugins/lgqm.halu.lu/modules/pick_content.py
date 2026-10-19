# -*- coding: utf-8 -*-
"""pick-content：从目录里挑出 halu 格式文章，规范化。

从 ``src/builtins/transform.py::PICK_HALU`` 迁移。K8 后新增：

- 从 ``ctx.params[_PARAM_KEY]`` 读 base 列表，写入当前源的
  ``constants.json`` 的 ``_CONSTANTS_KEY`` 路径（经 ``ctx.uri``）；
- 把正文里的**无头图片链接**归一化为
  ``url-bases://assets/sources/<ns>:<name>/@<key>?path=<rel>``；
- 把**内联 data URI 图片**解码、落盘到 ``assets/cache/``，
  并把 src 改写为 ``get://assets/cache/<name>``。

**归一化策略是本插件的事**，不是基础设施的约定：

- 具体目标 URI 由 ``_URL_BASES_PREFIX`` / ``_CONSTANTS_KEY`` 决定；
- 未来换 base 字段、存别的位置、区分多种 bases —— 改**本文件**即可，
  ``src/resource/links.py`` 不用动。
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

import yaml

from src.core import types as B
from src.core.console import Progress
from src.core.retry import RetryPolicy
from src.core.text import front_matter
from src.core.types import Bundle, Chapter
from src.module.context import ModuleContext
from src.module.module import Module, ModuleManifest
from src.resource.asset import decode_data_uri
from src.resource.links import find_urls, is_headless, join_urls

_FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_PROGRESS_TICK_SEC = 0.05

# 本插件的归一化策略（改这里，不改 links.py）
_PARAM_KEY = "image_bases"                  # ctx.params 里的 key
_CONSTANTS_KEY = "halu.image_bases"         # constants.json 里的点分路径
_URL_BASES_PREFIX = "url-bases://assets/sources"
_CACHE_PREFIX = "get://assets/cache"         # data URI 落盘后引用的前缀

# Reader 消费的字段留在顶层；其余（volume/chapter/zid/aid 及未知键）归 extra
_CORE_KEYS = frozenset({
    "title", "type", "tags", "author", "date", "source", "description",
    "wiki_base", "wiki_path", "pipeline", "pipeline_params", "extra",
})


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

def _read_text_safe(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return p.read_text(encoding="gb18030", errors="replace")


def _default_title(p: Path) -> str:
    if p.name == "_index.md":
        return p.parent.name or "根目录"
    return p.stem


def _strip_leading(s: str) -> str:
    """循环剥掉前导 ``./`` 与 ``/``。"""
    while True:
        if s.startswith("./"):
            s = s[2:]
        elif s.startswith("/"):
            s = s[1:]
        else:
            return s


def _materialize_data_uri(src: str,
                          saver: Optional[Callable[[bytes, str],
                                                   Optional[str]]]
                          ) -> Optional[str]:
    """把 ``data:image/*;base64,...`` 落盘为 cache 文件。

    ``saver`` = ``ctx.save_image``（走 ``open://assets/cache/...``，用本
    插件自己的 token）；返回 ``get://assets/cache/<name>``；失败 → None。
    """
    if saver is None:
        return None
    data = decode_data_uri(src)
    if not data:
        return None
    name = saver(data, src)
    if not name:
        return None
    return f"{_CACHE_PREFIX}/{name}"


def _normalize_image_links(text: str, qualified: str, *,
                           saver: Optional[Callable[[bytes, str],
                                                    Optional[str]]] = None
                           ) -> str:
    """本插件的策略：改写无头图片 + 落盘 data URI 图片。

    - ``qualified`` 为空 且 ``saver`` 也为空 → 原样返回（跳过）。
    - data URI：解码 → 落盘 → 改写为 ``get://assets/cache/images/...``；
      失败则保持原样（不阻断归一化）。
    - 无头路径：改写为 ``url-bases://assets/.../@<key>?path=<rel>``；
      含 ``..`` → ``ValueError``。
    """
    if not qualified and saver is None:
        return text

    urls = list(find_urls(text))
    for u in urls:
        if not u.is_image:
            continue

        # ---- data URI ----
        if u.url.startswith("data:"):
            new = _materialize_data_uri(u.url, saver)
            if new:
                u.url = new
            continue

        # ---- 无头路径 ----
        if not qualified:
            continue
        if not is_headless(u.url):
            continue
        rel = _strip_leading(u.url)
        if not rel:
            continue
        if ".." in rel.split("/"):
            raise ValueError(f"图片路径含 '..': {u.url!r}")
        rel_q = quote(rel, safe="/")
        u.url = (
            f"{_URL_BASES_PREFIX}/{qualified}"
            f"/@{_CONSTANTS_KEY}?path={rel_q}"
        )

    return join_urls(text, urls)


def _fold_extra(meta: dict) -> dict:
    """把非核心字段折进 ``extra``：视图只透传该块，不再逐个识别键名。"""
    raw = meta.get("extra")
    extra = dict(raw) if isinstance(raw, dict) else {}
    for k in [x for x in meta if x not in _CORE_KEYS]:
        extra[k] = meta.pop(k)
    if extra:
        meta["extra"] = extra
    return meta


def _normalize(text: str, stem: str, qualified: str, *,
               saver: Optional[Callable[[bytes, str], Optional[str]]] = None
               ) -> str:
    """规范换行、补 title、核心字段留顶层 / 其余折入 extra、改写图片链接。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    m = _FM_RE.match(text)
    if m:
        raw_fm, body = m.group(1), text[m.end():]
        try:
            meta = yaml.safe_load(raw_fm)
        except yaml.YAMLError:
            meta = None
        if isinstance(meta, dict):
            meta.setdefault("title", stem)
            head = front_matter(_fold_extra(meta))
        else:                       # 非法 YAML：原文兜底，只补 title
            fm = raw_fm if re.search(r"(?m)^title\s*:", raw_fm) \
                else f'title: "{stem}"\n' + raw_fm
            head = f"---\n{fm}\n---\n"
    else:
        body = text
        head = front_matter({"title": stem})
    body = _normalize_image_links(body, qualified, saver=saver)
    return f"{head}\n{body}".rstrip("\n") + "\n"


class _Tick:
    """按时间节流的上报器：每 _PROGRESS_TICK_SEC 秒最多一次；最后一条强制。"""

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


# --------------------------------------------------------------------------- #
# 主逻辑
# --------------------------------------------------------------------------- #

def _write_image_bases(ctx: ModuleContext) -> None:
    """把 ``ctx.params[_PARAM_KEY]`` 写入当前源的 constants.json。

    空 / 非列表 / 全空字符串 → 不覆盖已有值。
    ``source_ns`` / ``source_name`` 缺失 → 跳过。
    """
    raw = ctx.params.get(_PARAM_KEY)
    if not isinstance(raw, list) or not raw:
        return
    bases = [str(b).strip() for b in raw if str(b).strip()]
    if not bases:
        return

    ns = (ctx.source_ns or "builtin").strip() or "builtin"
    name = (ctx.source_name or "").strip()
    if not name:
        return

    r = ctx.uri.send("json", f"assets/sources/{ns}:{name}/constants.json")
    if not r.ok:
        raise RuntimeError(f"写入 constants.json 失败：{r.data['message']}")

    jf = r.data
    jf[_CONSTANTS_KEY] = bases
    jf.flush()


def _qualified(ctx: ModuleContext) -> str:
    """拼 ``<ns>:<name>``（Identifier 格式）；``source_name`` 为空 → 空串。"""
    name = (ctx.source_name or "").strip()
    if not name:
        return ""
    ns = (ctx.source_ns or "builtin").strip() or "builtin"
    return f"{ns}:{name}"


def _run_pick_content(bundle: Optional[Bundle], ctx: ModuleContext):
    if bundle is None or not isinstance(bundle.data, Path):
        raise RuntimeError("pick-content 需要 directories bundle（data 为 Path）")

    _write_image_bases(ctx)
    qualified = _qualified(ctx)
    # 落盘 data URI 走 URI（用本插件自己的 token），不直接碰 assets 目录
    saver = ctx.save_image

    root = bundle.data
    all_md = [p for p in sorted(root.rglob("*.md"))]
    total = len(all_md)
    chapters: list[Chapter] = []

    tick = _Tick("normalize", total)

    for processed, p in enumerate(all_md, 1):
        text = _normalize(_read_text_safe(p), _default_title(p), qualified,
                          saver=saver)
        if not text.strip():
            tick.emit(ctx, processed, "", force=(processed == total))
            continue
        rel = p.relative_to(root).as_posix()
        if rel.endswith("/_index.md"):
            rel = rel[:-len("/_index.md")]
            is_volume = True
        elif rel == "_index.md":
            rel = ""
            is_volume = True
        else:
            rel = rel[:-3] if rel.endswith(".md") else rel
            is_volume = False
        chapters.append(Chapter.from_raw(rel, text, is_volume=is_volume))
        tick.emit(ctx, processed, rel, force=(processed == total))

    tick.emit(ctx, total, "", force=True)

    return Bundle(data=chapters, meta={"kind": B.BUILTIN_CHAPTERS,
                                       "n_md": len(chapters)})


PICK_CONTENT = Module(
    manifest=ModuleManifest(
        id="pick-content",
    name="抓取正文",
        io={B.BUILTIN_DIRECTORIES: B.BUILTIN_CHAPTERS},
        description="从目录里挑出 halu 格式文章，规范化；写 image_bases + 改写图片链接",
        params_schema={
            "properties": {
                _PARAM_KEY: {"type": "array"},
                "retry":    {"type": "object"},
            },
        },
        user_params=[_PARAM_KEY],
        supports_parallel=True,
        retry=RetryPolicy(max_times=1, delay=0.0),
        # 本插件经 ctx.uri 做的事：写当前源的 constants.json；渲染期展开
        # 图片 base 列表。占位符 pipeline 若带上本步骤，就按这里派生最小
        # 权限 token（``{ns}`` / ``{name}`` 由执行时的源信息替换）。
        uri_permissions=(
            f"json://assets/sources/{{ns}}:{{name}}/constants.json",
            f"url-bases://assets/sources/{{ns}}:{{name}}/**",
        ),
    ),
    run=_run_pick_content,
)


__all__ = ["PICK_CONTENT"]