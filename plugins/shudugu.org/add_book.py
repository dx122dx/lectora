# -*- coding: utf-8 -*-
"""速读谷（shudugu.org）快捷加书脚本。

用法（在 reader 根目录，用项目 venv 运行）::

    # 自动抓书名，生成默认 name/path，写入 sources.json
    python plugins/shudugu.org/add_book.py --url https://www.suduguu.com/51/

    # 离线（不联网）：用 book_id 当 name
    python plugins/shudugu.org/add_book.py --book-id 51 --offline

    # 只清掉某本书的中转缓存（assets 区；不影响已入库内容）
    python plugins/shudugu.org/add_book.py --book-id 51 --clear-cache

    # 真正跑更新（脚本只负责配置；首次会要求重新确认插件信任）
    python main.py sources update shudugu-51

脚本只改 ``sources.json``，**不碰 src/**。一条 source = 一本书。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import shutil
import sys
import types
from pathlib import Path
from typing import Optional

_THIS = Path(__file__).resolve()
_REPO = _THIS.parents[2]
_MODDIR = _THIS.parent / "modules"

# 直接 `python plugins/shudugu.org/add_book.py` 运行时，脚本目录在 sys.path[0]
# 而非仓库根；这里把仓库根加进去，让同级模块里的 `from src.core...` 可达。
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

# 本项目用自定义 loader 注册插件，不会把 `plugins` 挂成可导入的命名空间；
# 这里按文件直接加载同目录模块（与测试里的合成包手法一致），避免 import 失败。
_SYNTH = "__sdg_addbook_mods__"


def _load_synth(name: str):
    pkg = sys.modules.get(_SYNTH)
    if pkg is None:
        pkg = types.ModuleType(_SYNTH)
        pkg.__path__ = [str(_MODDIR)]
        sys.modules[_SYNTH] = pkg
    full = f"{_SYNTH}.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, _MODDIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


_book = _load_synth("book")
_common = _load_synth("common")

BASE_URL = _common.BASE_URL

_SOURCE_NS = "shudugu.org"                  # 插件命名空间（每源 assets 区的 ns）
_LEGACY_STAGE = "content/.cache/shudugu"    # 旧版缓存（content/ 下隐藏目录）—— 只清不留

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


def _fetch_title(book_id: str, base_url: str = BASE_URL) -> Optional[str]:
    """抓一次书籍页拿书名（1 个请求，走插件自带节流）。失败返回 None。"""
    url = f"{base_url.rstrip('/')}/{book_id}/"
    try:
        html = _common.decode_bytes(_common.fetch_bytes(
            url, policy=_book.GET_BOOK.manifest.retry,
            referer=f"{base_url.rstrip('/')}/",
            min_interval=2.0, jitter=0.6, read_timeout=30.0))
        return _book.parse_book_page(html).get("title") or None
    except Exception as e:                       # noqa: BLE001（尽力而为）
        print(f"  ⚠ 未能联网取书名（将用 book_id 兜底）：{e}")
        return None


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


def load_sources(path: Path) -> list:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    return data if isinstance(data, list) else []


def _source_book_id(entry: dict) -> str:
    for step in entry.get("pipeline", []):
        if isinstance(step, dict) and step.get("module") == "shudugu.org:get-book":
            return str(step.get("params", {}).get("book_id") or "")
    return ""


def merge_source(entries: list, entry: dict) -> list:
    """按 book_id 去重：相同则替换，否则追加。"""
    bid = _source_book_id(entry)
    for i, old in enumerate(entries):
        if _source_book_id(old) == bid:
            entries[i] = entry
            return entries
    entries.append(entry)
    return entries


def _assets_dir(repo: Path) -> Path:
    """assets 根：优先 config.json 的配置，取不到退回 ``<repo>/assets``。"""
    try:
        from src.core.config import AppConfig
        return Path(AppConfig(root=Path(repo)).assets_dir)
    except Exception:                        # noqa: BLE001（脚本尽力而为）
        return Path(repo) / "assets"


def source_name(book_id: str, name: Optional[str] = None) -> str:
    """本源名（== sources.json 里的 name，也是缓存目录名）。"""
    return name or f"shudugu-{_book.resolve_book_id(book_id, BASE_URL)}"


def cache_dir(book_id: str, repo: Path = _REPO,
              name: Optional[str] = None) -> Path:
    """本源中转缓存的物理位置（与 get-txt 的 URI 映射一致）：

    ``get://assets/modules/shudugu.org:get-txt/<name>``
    → ``<assets>/local/modules/shudugu.org/get-txt/<name>``。
    """
    return (_assets_dir(Path(repo)) / "local" / "modules" / _SOURCE_NS
            / "get-txt" / source_name(book_id, name))


def clear_cache(book_id: str, repo: Path = _REPO,
                name: Optional[str] = None) -> bool:
    """清空某本书的中转缓存（assets 区）—— 不影响已入库内容。"""
    bid = _book.resolve_book_id(book_id, BASE_URL)
    removed = False
    cache = cache_dir(bid, repo, name)
    if cache.is_dir():
        shutil.rmtree(cache, ignore_errors=True)
        print(f"已清空中转缓存：{cache}")
        removed = True
    legacy = Path(repo) / _LEGACY_STAGE / bid     # 旧版藏 content/ 下
    if legacy.is_dir():
        shutil.rmtree(legacy, ignore_errors=True)
        print(f"已清空旧版遗留缓存：{legacy}")
        removed = True
    if not removed:
        print(f"没有可清空的缓存：{cache}")
    return removed


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="速读谷快捷加书：把一本书追加进 sources.json")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--book-id", help="书籍 id，如 51")
    src.add_argument("--url", help="书籍页 URL，如 https://www.suduguu.com/51/")
    ap.add_argument("--name", help="源名（默认 shudugu-<book_id>；也是缓存目录名）")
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
    args = ap.parse_args(argv)

    if args.clear_cache:
        return 0 if clear_cache(args.book_id or args.url,
                                name=args.name) else 1

    bid = args.book_id or args.url
    title = None if args.offline else _fetch_title(bid)
    entry = build_source(
        bid, title=title, path=args.path, name=args.name,
        html_fallback=not args.no_html_fallback,
        min_interval=args.min_interval, jitter=args.jitter,
        read_timeout=args.read_timeout, force=args.force)

    src_path = Path(__file__).resolve().parent / "sources.json"
    if args.dry_run:
        print(json.dumps(entry, ensure_ascii=False, indent=2))
        print(f"\n（dry-run）将写入 {src_path}")
        return 0

    entries = merge_source(load_sources(src_path), entry)
    src_path.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(f"已写入 {len(entries)} 条 source 到 {src_path}")
    print(f"  name = {entry['name']}")
    print(f"  path = {entry['path']}")
    print(f"  book_id = {_source_book_id(entry)}")
    print("\n下一步（首次会要求重新确认插件信任）：")
    print(f"  python main.py sources update {entry['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
