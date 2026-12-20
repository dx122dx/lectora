# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""组件域：每个直接子项是一个域包，Session Component 类集中在该包的 ``component.py``。

``component.py`` 可导出本域多个 Component 类（如 catalog / plugin）。包
``__init__.py`` 不导入 ``component.py``；组件声明只写类属性，注册由入口通过
``Session.register[...]`` 显式完成，不依赖 import 副作用。
"""

__all__: list[str] = []
