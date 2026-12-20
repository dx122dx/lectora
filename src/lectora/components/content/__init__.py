# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内容层：VFS、Front Matter、章节视图。

对外子模块：

    vfs          VFS（content/ 的唯一访问入口）
    frontmatter  Front Matter 解析 + Markdown 纯文本化
    library      Library（视图层：渲染 / 搜索 / 导航）

不在此处 re-export——调用方按需 ``from lectora.components.content.vfs import VFS``。
"""