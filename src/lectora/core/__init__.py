# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""生命周期机制：进程环境（Session 及其资源表）与引导期数据（Boot）。

只放「程序起来与收尾必须」的东西：组件注册与惰性创建、LIFO 收尾、启动参数
声明。通用工具（输出、HTTP、标识符、JSON、配置引擎）在 ``lectora.utils``。
为防止额外拉起重依赖，此包不做聚合导入。
"""

__all__: list[str] = []
