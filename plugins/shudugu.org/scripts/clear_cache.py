# -*- coding: utf-8 -*-
"""速读谷清中转缓存（``scripts run shudugu.org:clear-cache``）—— **只清缓存**。

整本 TXT 服务端限速明显，想重下整本前先把它清掉::

    python main.py scripts run shudugu.org:clear-cache 51

走 ``delete://assets/modules/shudugu.org:get-txt/cache/<id>``（目录删除需显式
``recursive`` —— 由脚本自己声明，不劳使用者操心）；所需权限声明在 ``plugin.json``
的 ``provides.scripts.clear-cache``。**已入库内容不受影响**。

（旧版把缓存藏在 ``content/.cache/shudugu/<id>/``；那个位置已废弃，脚本不再清理，
确认没用的可以手动删。）
"""
from __future__ import annotations

import argparse
import sys
from typing import Any

from src.plugin.script import PluginScript, ScriptManifest

from . import books as _books


def _parse_args(argv: list) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="scripts run shudugu.org:clear-cache",
        description="速读谷清中转缓存（不影响已入库内容）")
    ap.add_argument("book", metavar="BOOK",
                    help="书籍 id（51）或完整书籍页 URL")
    return ap.parse_args(argv)


def run(ctx: Any, argv: list) -> int:
    rel = _books.cache_rel(_parse_args(argv).book, ctx.plugin)
    resp = ctx.send("delete", rel, recursive="1")
    info = resp.data if isinstance(resp.data, dict) else {}
    if resp.ok:
        print(f"已清空中转缓存：{rel}（{int(info.get('removed') or 0)} 个条目）")
        return 0
    if info.get("code") == "not_found":
        # 与旧脚本一致：没东西可清算「没清到」，退出码 1
        print(f"没有可清空的缓存：{rel}")
        return 1
    print(f"✗ 清缓存失败：{info.get('message') or resp.data}", file=sys.stderr)
    return 1


#: 脚本声明（描述 / 用法 / 所需权限以 plugin.json 的 provides.scripts 为准）。
SCRIPT = PluginScript(
    manifest=ScriptManifest("clear-cache", description="速读谷清中转缓存"),
    run=run,
)


__all__ = ["SCRIPT", "run"]
