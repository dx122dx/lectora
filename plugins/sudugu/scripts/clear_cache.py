# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""速读谷清中转缓存（``scripts run sudugu:clear-cache``）—— **只清缓存**。

整本 TXT 服务端限速明显，想重下整本前先把它清掉::

    python main.py scripts run sudugu:clear-cache 51

走 ``ctx.reader.assets.delete``（目录删除需显式 ``recursive`` —— 由脚本自己声明，
不劳使用者操心）；所需权限声明在 ``plugin.json`` 的
``provides.scripts.clear-cache``。**已入库内容不受影响**。
"""
from __future__ import annotations

import argparse
from typing import Any

from lectora.facade import FacadeError, FacadeNotFound
from lectora.components.plugin.script import PluginScript, ScriptManifest

from . import books as _books


def _parse_args(argv: list) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="scripts run sudugu:clear-cache",
        description="速读谷清中转缓存（不影响已入库内容）")
    ap.add_argument("book", metavar="BOOK",
                    help="书籍 id（51）或完整书籍页 URL")
    return ap.parse_args(argv)


def run(ctx: Any, argv: list) -> int:
    rel = _books.cache_rel(_parse_args(argv).book, ctx.plugin)
    try:
        info = ctx.reader.assets.delete(rel, recursive=True)
    except FacadeNotFound:
        # 没东西可清 = 没清到，退出码 1
        print(f"没有可清空的缓存：{rel}")
        return 1
    except FacadeError as e:
        ctx.log.error(f"✗ 清缓存失败：{e.message}")
        return 1
    print(f"已清空中转缓存：{rel}（{int(info.get('removed') or 0)} 个条目）")
    return 0


#: 脚本声明（描述 / 用法 / 所需权限以 plugin.json 的 provides.scripts 为准）。
SCRIPT = PluginScript(
    manifest=ScriptManifest("clear-cache", name="清缓存", description="速读谷清中转缓存"),
    run=run,
)


__all__ = ["SCRIPT", "run"]
