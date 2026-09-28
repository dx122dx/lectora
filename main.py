#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临高启明本地阅读器 · 主入口（数据驱动：数据源 sources.json / 导出格式 exportConfig.json）

用法：
    python main.py browse                      # 启动本地 Web 阅读器
    python main.py list                        # 列出根目录
    python main.py list 0001                   # 列出某目录
    python main.py read 0001/0001              # 终端阅读章节
    python main.py export 0001 -f DOCX         # 导出
    python main.py update                      # 更新全部数据源
    python main.py update huijiwiki            # 只更新指定源
"""
from src.cli import main

if __name__ == "__main__":
    main()