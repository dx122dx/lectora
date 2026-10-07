# -*- coding: utf-8 -*-
"""速读谷（shudugu.org）快捷加书脚本（框架内脚本，声明见 ``plugin.json``）。

用法（项目根目录）::

    # 自动抓书名，生成默认 name/path（1 个请求）
    python main.py scripts run shudugu.org:add-book --url https://www.suduguu.com/51/

    # 离线（不联网）：用 book_id 当 name
    python main.py scripts run shudugu.org:add-book --book-id 51 --offline

    # 只清某本书的中转缓存（不影响已入库内容）
    python main.py scripts run shudugu.org:add-book --book-id 51 --clear-cache

    # 先看将要写入的条目、不落盘
    python main.py scripts run shudugu.org:add-book --book-id 51 --dry-run

    # 真正跑更新（首次会要求重新确认插件信任）
    python main.py sources update shudugu-51

三点与旧独立脚本（``plugins/shudugu.org/add_book.py``）不同：

1. **写入落在本地贡献覆盖层**，不碰插件目录 ——
   ``assets/local/plugins/shudugu.org/contributions.json``。插件目录是代码、参与
   内容指纹，写它会让每次加书都要重新确认信任；覆盖层是数据，指纹保持稳定；
2. **资源读写经 ``ctx.uri``**：清缓存走 ``delete://assets/modules/...``（所需权限
   声明在 ``plugin.json`` 的 ``provides.scripts.add-book``），不再自己拼物理路径；
3. **去重口径改为「按源名覆盖」**：默认 ``--name`` 就是从 ``book_id`` 派生的
   （``shudugu-<id>``），正常流程与旧的「按 book_id 覆盖」等价；想给同一本书建
   第二个源，显式 ``--name`` 即可（旧脚本会静默覆盖掉前一条）。

联网只发生在抓书名那一次（``--offline`` 可关）；请求仍走插件自带的节流与重试。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from typing import Any, Optional

# 插件根在 sys.path[0] 上（见 plugin/root.py 的按插件隔离），所以同插件的内部包
# 直接常规导入即可 —— 旧独立脚本为此要自建 sys.path 与合成包。
from modules import book as _book
from modules import common as _common

from src.plugin.script import PluginScript, ScriptManifest

BASE_URL = _common.BASE_URL

_NS = _common.PLUGIN_NS                       # 本插件命名空间：shudugu.org
_UNSAFE = '/\\:*?"<>|\t\n\r'

# Windows 保留名（大小写不敏感）—— 目录名撞上会无法创建 / 行为异常
_WIN_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)})
_MAX_NAME = 80


def _safe(s: str, *, max_len: int = _MAX_NAME) -> str:
    """书名 → 可作目录名的安全片段。

    - 非法字符（``/\\:*?"<>|`` 与控制字符）替换为 ``_``；
    - 去首尾空白与点（Windows 不允许目录名以点结尾）；
    - Windows 保留名（CON / NUL / COM1…）加 ``_`` 前缀；
    - 超长截断为「可读前缀 + 短哈希」，保留唯一性。
    """
    s = "".join("_" if ch in _UNSAFE else ch for ch in str(s or ""))
    s = s.strip().strip(".") or "book"
    if s.split(".")[0].upper() in _WIN_RESERVED:
        s = "_" + s
    if len(s) > max_len:
        digest = hashlib.sha1(s.encode("utf-8")).hexdigest()[:8]
        s = s[:max_len - 9].rstrip(" .") + "-" + digest
    return s


def cache_rel(book_id: str, ns: str = _NS) -> str:
    """一书中转缓存的**内部寻址**路径（不含 runner 前缀）。

    ``assets/modules/<ns>:get-txt/cache/<book_id>``
    → ``<assets>/local/modules/<ns>/get-txt/cache/<book_id>``。
    """
    bid = _book.resolve_book_id(book_id, BASE_URL)
    return f"assets/modules/{ns}:get-txt/cache/{bid}"


def build_source(book_id: str, *, title: Optional[str] = None,
                 path: Optional[str] = None, name: Optional[str] = None,
                 html_fallback: bool = True, min_interval: float = 2.0,
                 jitter: float = 0.6, read_timeout: float = 30.0,
                 force: bool = False) -> dict:
    """构造一条 source 配置 dict（与 README 模板一致）。"""
    bid = _book.resolve_book_id(book_id, BASE_URL)
    if name is None:
        name = f"shudugu-{bid}"
    if path is None:
        # 有书名就用书名建目录（非法字符替换为 _），否则退回 book_id
        path = f"Shudugu/{_safe(title or bid)}/"
    pipeline: list = [
        {"module": "shudugu.org:get-book",
         "params": {"book_id": bid, "min_interval": min_interval,
                    "jitter": jitter}},
        {"module": "shudugu.org:get-txt",
         "params": {"html_fallback": html_fallback,
                    **({"force": True} if force else {})}},
        "shudugu.org:split-txt",
        "shudugu.org:fill-chapters",
        "builtin:update-library",
    ]
    return {
        "name": name,
        "description": f"速读谷：{title or bid}",
        "path": path,
        "parallel": False,
        "pipeline": pipeline,
    }


def _fetch_title(book_id: str, *, base_url: str = BASE_URL) -> Optional[str]:
    """抓一次书籍页拿书名（1 个请求，走插件自带节流）。失败返回 ``None``。

    用 ``get-book`` 模块自己的 ``retry`` 策略（与模块同口径）；域名自愈留给模块，
    这里与旧脚本一致只用默认域名。
    """
    base = base_url.rstrip("/")
    url = f"{base}/{_book.resolve_book_id(book_id, base)}/"
    try:
        html = _common.decode_bytes(_common.fetch_bytes(
            url, policy=_book.GET_BOOK.manifest.retry,
            referer=f"{base}/",
            min_interval=2.0, jitter=0.6, read_timeout=30.0))
        return _book.parse_book_page(html).get("title") or None
    except Exception as e:                       # noqa: BLE001（尽力而为）
        print(f"  ⚠ 未能联网取书名（将用 book_id 兜底）：{e}")
        return None


def _clear_cache(ctx: Any, book_id: str) -> int:
    """清某本书的中转缓存（走 ``delete://``，目录需显式 recursive）。"""
    rel = cache_rel(book_id, ctx.plugin)
    resp = ctx.send("delete", rel, recursive="1")
    info = resp.data if isinstance(resp.data, dict) else {}
    if resp.ok:
        print(f"已清空中转缓存：{rel}"
              f"（{int(info.get('removed') or 0)} 个条目）")
        return 0
    if info.get("code") == "not_found":
        # 与旧脚本一致：没东西可清算「没清到」，退出码 1
        print(f"没有可清空的缓存：{rel}")
        return 1
    print(f"✗ 清缓存失败：{info.get('message') or resp.data}",
          file=sys.stderr)
    return 1


def _parse_args(argv: list) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="scripts run shudugu.org:add-book",
        description="速读谷快捷加书：把一本书追加进本地覆盖层")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--book-id", help="书籍 id，如 51")
    src.add_argument("--url", help="书籍页 URL，如 https://www.suduguu.com/51/")
    ap.add_argument("--name", help="源名（默认 shudugu-<book_id>）")
    ap.add_argument("--path", help="VFS 落库目录，默认 Shudugu/<书名>/")
    ap.add_argument("--no-html-fallback", action="store_true")
    ap.add_argument("--min-interval", type=float, default=2.0)
    ap.add_argument("--jitter", type=float, default=0.6)
    ap.add_argument("--read-timeout", type=float, default=30.0)
    ap.add_argument("--force", action="store_true",
                    help="在 get-txt 参数里加 force:true（强制重下整本）")
    ap.add_argument("--offline", action="store_true",
                    help="不联网取书名，直接用 book_id 兜底")
    ap.add_argument("--clear-cache", action="store_true",
                    help="只清空该书的中转缓存并退出")
    ap.add_argument("--dry-run", action="store_true",
                    help="只打印将要写入的条目，不落盘")
    return ap.parse_args(argv)


def run(ctx: Any, argv: list) -> int:
    """脚本入口：``ctx`` 是受限的 ScriptContext，``argv`` 是原样转交的参数。"""
    args = _parse_args(argv)

    if args.clear_cache:
        return _clear_cache(ctx, args.book_id or args.url)

    bid = args.book_id or args.url
    title = None if args.offline else _fetch_title(bid)
    entry = build_source(
        bid, title=title, path=args.path, name=args.name,
        html_fallback=not args.no_html_fallback,
        min_interval=args.min_interval, jitter=args.jitter,
        read_timeout=args.read_timeout, force=args.force)

    if args.dry_run:
        print(json.dumps(entry, ensure_ascii=False, indent=2))
        print("\n（dry-run）将写入本地覆盖层："
              f"assets/local/plugins/{ctx.plugin}/contributions.json")
        return 0

    # 唯一的写入路径：宿主读-改-写覆盖层（同源名覆盖，新源名追加）。
    # ``contribute`` 由宿主落盘、不经 token，因此不需要额外 URI 权限。
    name = str(entry.pop("name"))
    ctx.contribute("source", name, entry)
    print(f"已写入数据源：{ctx.plugin}:{name}")
    print(f"  path = {entry['path']}")
    print(f"  book_id = {_book.resolve_book_id(bid, BASE_URL)}")
    print("\n下一步（首次会要求重新确认插件信任）：")
    print(f"  python main.py sources update {name}")
    return 0


#: 脚本声明（展示信息与所需权限以 plugin.json 的 provides.scripts.add-book 为准）。
SCRIPT = PluginScript(
    manifest=ScriptManifest("add-book", description="速读谷快捷加书"),
    run=run,
)


__all__ = ["SCRIPT", "BASE_URL", "build_source", "cache_rel", "run"]
