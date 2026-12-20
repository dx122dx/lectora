# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""程序内标识符的 URL-safe 字符表：**唯一实现**。

限定名（token 名、``Identifier`` 的 ns / name、插件 id……）由若干「段」组成，
每段只允许 ``A-Za-z0-9._~:@-``；``/`` 是段分隔符，``.`` / ``..`` 段禁用。
这些字符同时是 URI path 的安全字符，因此限定名可以直接落进 URI 路径、
token 文本与落盘键，不需要再做一层转义。
"""
from __future__ import annotations

import re

URL_SAFE_NAME_CHARS = "A-Za-z0-9._~:@-"
"""限定名每段允许的字符（字母数字与 ``-_.~:@``）。"""

_SEGMENT_RE = re.compile(rf"^[{URL_SAFE_NAME_CHARS}]+$")


def check_name_segment(value: str, *, what: str = "名称") -> None:
    """单段校验；不合法抛 ``ValueError``。"""
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what}不能为空")
    if value in (".", ".."):
        raise ValueError(f"{what}不能是 . / ..")
    if _SEGMENT_RE.fullmatch(value) is None:
        raise ValueError(
            f"{what}含非法字符（只允许 {URL_SAFE_NAME_CHARS}）：{value!r}")


def check_qualified_name(name: str, *, what: str = "限定名") -> None:
    """多段限定名校验：非空、无空段、每段合法、禁 ``.`` / ``..``。"""
    if not isinstance(name, str) or not name:
        raise ValueError(f"{what}不能为空")
    for seg in name.split("/"):
        if not seg:
            raise ValueError(f"{what}不能含空段：{name!r}")
        check_name_segment(seg, what=what)


__all__ = ["URL_SAFE_NAME_CHARS", "check_name_segment", "check_qualified_name"]
