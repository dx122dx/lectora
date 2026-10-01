#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临高启明本地阅读器 · 主入口（数据驱动：数据源 sources.json / 导出格式 exportConfig.json）

用法：
    python main.py browse                        # 启动本地 Web 阅读器
    python main.py list                          # 列出根目录
    python main.py list Halu/0004                # 列出某目录
    python main.py read Halu/0004/0001           # 终端阅读章节
    python main.py export Halu/0004 -f builtin:docx  # 导出
    python main.py sources                       # 查看数据源（默认只读）
    python main.py sources huijiwiki             # 看指定源详情
    python main.py sources --update              # 更新全部默认源
"""
from src.cli import main

if __name__ == "__main__":
    main()