# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""外部域：把外部 URL 标注成 ``get://external/...``。

origin 只解码、**不下载** —— 下载是 ``AssetStore`` 的职责，且后端代理端点有
自己的 origin 白名单（见 ``docs/internal_uri.md`` 的 SSRF 一节）。
"""
from __future__ import annotations

import urllib.parse

from .base import Domain


class ExternalDomain(Domain):
    """外部 URL 的语义标注。"""

    def url(self, target: str) -> str:
        """返回外部 URL 本身（走一遍 origin，便于统一权限与日志）。"""
        encoded = urllib.parse.quote(str(target or ""), safe="")
        return self._call(f"get://external/{encoded}")


__all__ = ["ExternalDomain"]
