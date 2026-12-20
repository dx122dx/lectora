# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""长输出分页：pypager（可选）→ less.exe → 直接打印。

pypager 是纯 Python 分页器，支持搜索与 less 键位；但不因内容短于一屏而
自动退出，所以这里先按行数判断，短内容绝不进全屏。非 TTY / NO_PAGER /
READER_PAGER=cat 一律直接打印。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Optional


def _enabled() -> bool:
    if os.environ.get("NO_PAGER"):
        return False
    if os.environ.get("READER_PAGER", "").strip().lower() == "cat":
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    return bool(getattr(sys.stdout, "isatty", lambda: False)()
                and getattr(sys.stdin, "isatty", lambda: False)())


def _height() -> int:
    try:
        return max(8, shutil.get_terminal_size().lines)
    except Exception:  # noqa: BLE001 —— 终端尺寸拿不到时给保守值
        return 24


def needs_page(text: str) -> bool:
    """内容是否超过一屏（pypager 不会自己判断，必须我们来）。"""
    if not text:
        return False
    lines = text.count("\n") + (0 if text.endswith("\n") else 1)
    return lines > max(1, _height() - 1)


def _page_pypager(text: str) -> bool:
    try:
        from prompt_toolkit.formatted_text import ANSI
        from pypager.pager import Pager
        from pypager.source import FormattedTextSource
    except Exception:  # noqa: BLE001 —— 可选依赖缺失 / 版本不兼容
        return False
    try:
        pager = Pager()
        pager.add_source(FormattedTextSource(ANSI(text)))
        pager.run()
        return True
    except Exception:  # noqa: BLE001 —— 终端能力不足时交给 less / 直接打印
        return False


def _page_less(text: str) -> bool:
    exe = shutil.which("less")
    if not exe:
        return False
    env = dict(os.environ)
    env.setdefault("LESSCHARSET", "utf-8")
    env.setdefault("LESS", "-R")
    try:
        subprocess.run(
            [exe, "-R", "-F", "-X"],
            input=text, text=True, encoding="utf-8", errors="replace",
            env=env, check=False)
        return True
    except Exception:  # noqa: BLE001 —— less 启动失败，回退直接打印
        return False


def page_text(text: str, *, force: bool = False) -> bool:
    """尝试分页；返回 True 表示已消费输出，False 表示调用方应直接打印。"""
    if not text:
        return True
    if not force and not _enabled():
        return False
    if not force and not needs_page(text):
        return False
    if _page_pypager(text):
        return True
    return _page_less(text)


def pager_hint() -> Optional[str]:
    """帮助里给一句安装/关闭提示（非 TTY 不显示）。"""
    if not _enabled():
        return None
    if shutil.which("less") or _has_pypager():
        return None
    return "未安装 pypager / less：长帮助将直接输出；可 `uv sync --extra pypager`"


def _has_pypager() -> bool:
    try:
        import pypager  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


__all__ = ["page_text", "needs_page", "pager_hint"]
