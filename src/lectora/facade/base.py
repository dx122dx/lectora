# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""子域基类与路径拼装工具。

子域只做两件事：**拼内部 URI**、**把结果解包或转成 FacadeError**。鉴权、
路径解析、内容产出仍在 ``resource`` 层（``UriRegistry.resolve`` 是唯一鉴权点），
这里不复制任何判定。
"""
from __future__ import annotations

import urllib.parse
from typing import TYPE_CHECKING, Any

from .errors import unwrap

if TYPE_CHECKING:  # 仅类型：facade → 子域是运行期惰性 import
    from .facade import Facade


def path_segment(value: Any) -> str:
    """单段路径参数编码（对应 origin 侧会 ``unquote`` 回来的段）。"""
    return urllib.parse.quote(str(value or ""), safe="")


def content_path(value: Any) -> str:
    """内容相对路径：content origin **不解码**，这里也不编码。"""
    return str(value or "").strip("/")


class Domain:
    """子域基类：持有 facade（身份 + registry），不持有任何环境对象。"""

    __slots__ = ("_facade",)

    def __init__(self, facade: "Facade") -> None:
        self._facade = facade

    def _call(self, uri: str, /, **params: Any) -> Any:
        """一次鉴权调用：成功返 data，失败抛 FacadeError 子类。

        ``uri`` 是 positional-only：参数表里允许出现同名的 ``uri=...``
        （token 的 ``test`` 就是这么传的）。
        """
        return unwrap(self._facade.invoke(uri, **params))


__all__ = ["Domain", "content_path", "path_segment"]
