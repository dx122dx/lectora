# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``sudugu`` 插件的脚本包（``scripts run`` 的入口都在这里）。

两个脚本各管一件事：``add-book`` 只加书、``clear-cache`` 只清中转缓存；
共享实现（书名清洗 / 源条目模板 / 抓书名 / 缓存寻址 / 配置旋钮）在
``scripts/books.py``。声明（描述 / 用法 / 所需权限）在 ``plugin.json`` 的
``provides.scripts``。
"""
