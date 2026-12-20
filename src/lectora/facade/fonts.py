# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""字体域：本机字体清单（``get://fonts/local``）。

清单是**建议值**：任意族名 / 任意 ``.ttf/.ttc/.otf`` 路径仍然可用。
"""
from __future__ import annotations

from lectora.components.resource.fonts import FontFace
from .base import Domain


class FontsDomain(Domain):
    """本机字体（只读、不联网）。"""

    def local(self) -> list[FontFace]:
        """本机可用的字体面清单（TTC 内每个 face 各一项）。"""
        return self._call("get://fonts/local")


__all__ = ["FontsDomain"]
