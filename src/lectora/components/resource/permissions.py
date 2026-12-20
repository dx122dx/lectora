# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""启动期身份的能力集合。

权限串是 URI 通配符（与 ``SecurityManager.check`` 同一套语义）；签发在
组件装配时完成（ROOT → ``component/<name>``），命令层只收到入口授予的
那一枚 token。
"""

#: 占位符流水线的**专用身份**：只读内容 / 资源。占位符由 VFS 在读取章节时
#: 触发，不该借用 CLI 的管理身份 —— 它只需要把流水线跑起来所需的读权限
#: （写权限由写盘方在 pipeline 文件里另发的凭证提供）。
PLACEHOLDER_PERMISSIONS = (
    "get://assets/**",
    "get://content/**",
    "url-bases://assets/**",
    "library://content/**",
)


__all__ = ["PLACEHOLDER_PERMISSIONS"]
