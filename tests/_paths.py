# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""测试树的仓库根定位：全树唯一来源。

测试文件不再各自计算 ``__file__`` 的父级 —— 它们会随域目录下沉，散落的
``parent.parent`` 会静默指向错误目录。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
PLUGINS = ROOT / "plugins"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

__all__ = ["FIXTURES", "PLUGINS", "ROOT", "SRC"]
