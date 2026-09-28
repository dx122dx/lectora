# -*- coding: utf-8 -*-
"""Front Matter 解析与 Markdown 纯文本化。

``parse_front_matter`` / ``strip_front_matter`` 的实现留在 ``core.frontmatter``
（core 层自足，供 ``Chapter`` 使用）；本模块 re-export 它们，并加 data 层
专有的文本工具。
"""
from __future__ import annotations

import re

from ..core.frontmatter import (parse_front_matter,  # noqa: F401
                                strip_front_matter)

_INLINE_RE: list[tuple] = [
    (re.compile(r"!\[([^\]]*)\]\([^)]*\)?"), r"[图片: \1]"),
    (re.compile(r"\[([^\]]*)\]\([^)]*\)"), r"\1"),
    (re.compile(r"\*\*([^*]+)\*\*"), r"\1"),
    (re.compile(r"__([^_]+)__"), r"\1"),
    (re.compile(r"\*([^*]+)\*"), r"\1"),
    (re.compile(r"_([^_]+)_"), r"\1"),
    (re.compile(r"`([^`]+)`"), r"\1"),
]


def natural_key(s: str) -> list:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def norm_tags(raw: object) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    s = str(raw).strip()
    if not s:
        return []
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    return [x.strip() for x in re.split(r"[,，;；、]+", s) if x.strip()]


def yaml_quote(s: str) -> str:
    out = str(s)
    out = out.replace("\\", "\\\\")
    out = out.replace('"', '\\"')
    out = out.replace("\n", "\\n")
    out = out.replace("\r", "\\r")
    out = out.replace("\t", "\\t")
    return '"' + out + '"'


def yaml_dump(data: object, indent: int = 2) -> str:
    import yaml
    return yaml.safe_dump(
        data, allow_unicode=True, sort_keys=False,
        default_flow_style=False, indent=indent,
    ).rstrip("\n")


def md_to_text(md: str) -> str:
    body = strip_front_matter(md)
    out: list[str] = []
    in_code = False
    for line in body.splitlines():
        s = line.rstrip()
        if s.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            out.append(s)
            continue
        t = s.strip()
        if not t:
            out.append("")
            continue
        if t.startswith("#"):
            t = re.sub(r"^#{1,6}\s*", "", t)
        elif t.startswith(">"):
            t = re.sub(r"^>\s?", "", t)
        elif re.match(r"^[-*+]\s+", t):
            t = re.sub(r"^[-*+]\s+", "", t)
        elif re.match(r"^\d+[.、)]\s*", t):
            t = re.sub(r"^\d+[.、)]\s*", "", t)
        elif re.match(r"^(-{3,}|\*{3,}|_{3,})\s*$", t):
            out.append("")
            continue
        for pat, rep in _INLINE_RE:
            t = pat.sub(rep, t)
        t = re.sub(r"<[^>]+>", "", t)
        out.append(t)
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + ("\n" if text.strip() else "")


__all__ = [
    "parse_front_matter", "strip_front_matter",
    "natural_key", "norm_tags", "yaml_quote", "yaml_dump", "md_to_text",
]