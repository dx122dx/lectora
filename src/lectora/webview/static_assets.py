# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""静态首页读取：Vite 构建产物已自带内容哈希，首页原样返回。"""
from __future__ import annotations

import html as html_lib
from pathlib import Path

from lectora.utils.console import get_logger

_log = get_logger("webview")

_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _index_page() -> str:
    """读取构建后的静态首页；读不到时返回可读的错误页，不裸抛。"""
    p = _STATIC_DIR / "index.html"
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        _log.error("静态首页不可读：%s", p)
        return (
            "<!DOCTYPE html><meta charset=utf-8><title>reader</title>"
            "<p>静态资源缺失：static/index.html 不可读"
        )
    except UnicodeDecodeError as e:
        _log.error("静态首页读取失败：%s", e)
        return (
            "<!DOCTYPE html><meta charset=utf-8><title>reader</title>"
            f"<p>静态资源读取失败：{html_lib.escape(str(e))}"
        )
