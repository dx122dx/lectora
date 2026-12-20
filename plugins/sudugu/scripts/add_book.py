# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""速读谷加书（``scripts run sudugu:add-book``）—— **只加书**。

用法（项目根目录）::

    python main.py scripts run sudugu:add-book 51
    python main.py scripts run sudugu:add-book https://www.suduguu.com/51/
    python main.py scripts run sudugu:add-book 51 --dry-run   # 只预览不落盘
    python main.py scripts run sudugu:add-book 51 --force     # 忽略缓存全量重下
    python main.py sources update sudugu-51                        # 真正抓取

请求类旋钮**不堆 flag**，改读插件配置（``data/plugins/sudugu/config.json``）::

    python main.py plugins config set sudugu min_interval=2.5        # 持久化
    python main.py plugins config set sudugu title_fetch=false       # 不联网取书名
    python main.py -cplugin:sudugu:min_interval=2.5 scripts run ...  # 只本次

写入落在**本地动态层** ``data/plugins/sudugu/contributions.json``（不碰插件
目录，所以内容指纹不变、不需要重新确认信任）；所需权限声明在 ``plugin.json`` 的
``provides.scripts.add-book``。清缓存是另一个脚本（``sudugu:clear-cache``）。
"""
from __future__ import annotations

import argparse
import json
from typing import Any

from modules import book as _book

from lectora.components.plugin.script import PluginScript, ScriptManifest

from . import books as _books


def _parse_args(argv: list) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="scripts run sudugu:add-book",
        description="速读谷加书：把一本书追加进本地动态层")
    ap.add_argument("book", metavar="BOOK",
                    help="书籍 id（51）或完整书籍页 URL")
    ap.add_argument("--name", help="源名（默认 sudugu-<id>）")
    ap.add_argument("--path", help="VFS 落库目录（默认 Sudugu/<book_id>/）")
    ap.add_argument("--force", action="store_true",
                    help="在 get-txt 参数里加 force:true（忽略缓存全量重下）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只打印将要写入的条目，不落盘")
    return ap.parse_args(argv)


def run(ctx: Any, argv: list) -> int:
    """脚本入口：``ctx`` 是受限的 ScriptContext，``argv`` 是逐字转交的参数。"""
    args = _parse_args(argv)
    knobs = _books.knobs(ctx.settings)

    title = None
    if knobs["title_fetch"]:
        title = _books.fetch_title(
            args.book, min_interval=knobs["min_interval"],
            jitter=knobs["jitter"], read_timeout=knobs["read_timeout"])
    entry = _books.build_source(
        args.book, title=title, path=args.path, name=args.name,
        html_fallback=knobs["html_fallback"],
        min_interval=knobs["min_interval"], jitter=knobs["jitter"],
        force=args.force)

    if args.dry_run:
        print(json.dumps(entry, ensure_ascii=False, indent=2))
        print("\n（dry-run）未落盘；去掉 --dry-run 即写入 "
              f"data/plugins/{ctx.plugin}/contributions.json")
        return 0

    ident = str(entry["id"])
    # 唯一写入路径：经贡献 URI（宿主读-改-写动态层），权限见 plugin.json。
    # 条目自带的 id 必须与 URI 身份一致（resolver 核对，不一致直接拒绝）；
    # name 是人读名，不参与标识。
    view = ctx.contribute("source", ident, entry)
    human = str(view["name"] or "")
    print(f"已{'覆盖' if view['replaced'] else '新增'}数据源："
          f"{view['id'] or ident}" + (f"（{human}）" if human else ""))
    print(f"  path = {entry['path']}")
    print(f"  book_id = {_book.resolve_book_id(args.book, _books.BASE_URL)}")
    print(f"\n下一步：python main.py sources update {ident}")
    return 0


#: 脚本声明（描述 / 用法 / 所需权限以 plugin.json 的 provides.scripts 为准）。
SCRIPT = PluginScript(
    manifest=ScriptManifest("add-book", name="加书", description="速读谷加书"),
    run=run,
)


__all__ = ["SCRIPT", "run"]
