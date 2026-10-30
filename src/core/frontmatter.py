# -*- coding: utf-8 -*-
"""Front matter 解析原语（core 层无业务依赖）。

``content.model.Chapter`` 与 ``content.frontmatter`` 共用。
"""
from __future__ import annotations

import re
from typing import Any, NotRequired, TypedDict

import yaml

from ..typecheck import meta_errors

_FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_FM_STRIP_RE = re.compile(r"\A---\s*\n.*?\n---\s*\n?", re.DOTALL)


class FrontMatter(TypedDict, total=False):
    """章节 front matter（YAML）的已知键**契约**。

    仅用于文档 + 校验（配合 :func:`src.typecheck.is_meta` 做已知键宽容校验）。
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
    pipeline_params: dict[str, Any]


def parse_front_matter(text: str) -> dict[str, Any]:
    """解析文本开头的 Front Matter；失败 / 非 dict → 返回 {}。"""
    m = _FM_RE.match(text)
    if not m:
        return {}
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def front_matter_errors(value: Any) -> list[str]:
    """``value`` 作为 front matter 的已知键类型问题（空 = 通过）。

    未知键放行（front matter 是开放形态）。
    """
    return meta_errors(value, FrontMatter)


def strip_front_matter(text: str) -> str:
    """去掉文本开头的 Front Matter 区段（若存在）。"""
    return _FM_STRIP_RE.sub("", text, count=1)


__all__ = ["FrontMatter", "parse_front_matter", "front_matter_errors",
           "strip_front_matter"]