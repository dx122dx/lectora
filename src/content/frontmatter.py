# -*- coding: utf-8 -*-
"""Front Matter 解析与目录排序工具。

``parse_front_matter`` / ``strip_front_matter`` 的实现留在 ``core.frontmatter``
（core 层自足，供 ``Chapter`` 使用）；本模块 re-export 它们，并加 data 层
专有的排序 / 标签工具。
"""
from __future__ import annotations

import re

from ..core.frontmatter import (parse_front_matter,  # noqa: F401
                                strip_front_matter)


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


__all__ = [
    "parse_front_matter", "strip_front_matter",
    "natural_key", "norm_tags",
]