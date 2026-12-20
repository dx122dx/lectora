#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""临高启明本地阅读器 · 主入口（数据驱动：数据源 sources.json / 导出格式 exportConfig.json）

用法：
    python main.py browse                        # 启动本地 Web 阅读器
    python main.py list                          # 列出根目录
    python main.py list Halu/0004                # 列出某目录
    python main.py read Halu/0004/0001           # 终端阅读章节
    python main.py export Halu/0004 -f builtin:docx  # 导出
    python main.py sources list                  # 列出数据源
    python main.py sources info huijiwiki        # 看指定源详情
    python main.py sources update                # 更新 builtin:default 组里到期的源
    python main.py contributions list             # 查看贡献
    python main.py tokens list                    # 查看持久化 token
    python main.py tasks list                     # 查看任务
    python main.py help export                    # 命令/主题帮助
"""
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from lectora.cli import main  # noqa: E402

if __name__ == "__main__":
    main()