# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Front Matter：解析、渲染与目录排序工具。

解析与渲染同处一模块：两侧的 YAML 口径必须一致（``---`` 包裹、末尾换行、
不手写引号规则）。``Chapter`` 与 VFS 都从这里取。
"""
from __future__ import annotations

import re
from typing import Any, TypedDict

import yaml

from lectora.typecheck import FreeDict, meta_errors

_FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_FM_STRIP_RE = re.compile(r"\A---\s*\n.*?\n---\s*\n?", re.DOTALL)


class FrontMatter(TypedDict, total=False):
    """章节 front matter（YAML）的已知键**契约**。

    仅用于文档 + 校验（配合 :func:`lectora.typecheck.is_meta` 做已知键宽容校验）。
    ``Chapter.meta`` 仍存 ``dict[str, Any]``，**保留所有未知键**，从不重建。

    已知键说明：

    - ``title`` / ``author`` / ``description`` / ``source``：文本
    - ``tags``：标签，单值或列表皆可
    - ``type`` / ``volume`` / ``chapter``：章节层级标记（``volume`` /
      ``chapter`` 可以是序号数字或字符串）
    - ``date`` / ``lastmod``：日期，YAML 会解析成 ``datetime``，故放宽为
      ``str | Any``
    - ``zid`` / ``aid``：站点内部 id（整数）
    - ``wiki_base`` / ``wiki_path``：来源 wiki 基址 / 路径
    - ``pipeline`` / ``pipeline_params``：占位符 pipeline 名与参数
    """

    title: str
    author: str
    description: str
    source: str
    tags: str | list[str]
    type: str
    volume: str | int
    chapter: str | int
    date: str | Any
    lastmod: str | Any
    zid: int
    aid: int
    wiki_base: str
    wiki_path: str
    pipeline: str
    pipeline_params: FreeDict


def parse_front_matter(text: str) -> FreeDict:
    """解析文本开头的 Front Matter；失败 / 非 dict → 返回 {}。"""
    m = _FM_RE.match(text)
    if not m:
        return {}
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def strip_front_matter(text: str) -> str:
    """去掉文本开头的 Front Matter 区段（若存在）。"""
    return _FM_STRIP_RE.sub("", text, count=1)


def front_matter(data: FreeDict) -> str:
    """dict → front matter 块（``---`` 包裹，末尾带换行，无空行）。

    加不加引号、多行字符串、``:``/``[`` 开头等特殊字符全交给 PyYAML 按规范
    决定：手写引号规则必然漏转义，标题里的换行会被 YAML 折叠成空格。
    """
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False,
                          default_flow_style=False, indent=2).rstrip("\n")
    return f"---\n{text}\n---\n"


def front_matter_errors(value: Any) -> list[str]:
    """``value`` 作为 front matter 的已知键类型问题（空 = 通过）。

    未知键放行（front matter 是开放形态）。
    """
    return meta_errors(value, FrontMatter)


def natural_key(s: str) -> list[int | str]:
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
    "FrontMatter", "front_matter", "front_matter_errors", "natural_key",
    "norm_tags", "parse_front_matter", "strip_front_matter",
]
