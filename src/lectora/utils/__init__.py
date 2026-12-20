# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""通用工具：与生命周期、资源管理无关的实现。

只依赖标准库与第三方；**不得** import ``core`` / ``components`` / ``lib``，
否则底座会反向依赖上层。为避免入口拉起重依赖，此包不做聚合导入。
"""

__all__: list[str] = []
