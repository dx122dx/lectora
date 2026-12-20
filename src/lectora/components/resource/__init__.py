# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""资源访问：URI 语义、Runner 注册、资源仓库、渲染。

对外子模块：

    uri           ParsedURI / Parser / UriRegistry / Runner / parse_resource
    runners       内置 Runner（get://assets / get://content / ... 分派）
    asset         AssetStore（URI → Path；常驻下载；字节落盘；Markdown 渲染）
    links         find_urls / is_headless / join_urls
    fonts         本机字体清单（get://fonts/local；pdf-render 反查字体文件）

不在此处 re-export——调用方按需 ``from lectora.components.resource.uri import ...``。
"""