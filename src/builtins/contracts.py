# -*- coding: utf-8 -*-
"""内置模块之间流通的磁盘格式契约。

跨模块共用的文档形状放这里：抓取阶段写、转换阶段读。只有单个模块用的
类型留在各自模块内。
"""
from __future__ import annotations

from typing import TypedDict


class PhMeta(TypedDict, total=False):
    """页面目录 ``meta.json``：抓取阶段留下的元数据。

    三个键都可能缺席（``url`` 只有 get-web 写），scrap 记录里其余字段原样
    保留，按开放形态处理——``is_meta`` 只校验这里声明的已知键。
    """
    url: str
    title: str
    author: str


__all__ = ["PhMeta"]
