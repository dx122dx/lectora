# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""CLI 命令节点。

注册是 import 副作用：装饰器把节点挂到父节点上；导入顺序即帮助里的命令顺序。
命令模块由 ``cli/component.py`` 按顺序导入，本包不聚合导入。
"""
