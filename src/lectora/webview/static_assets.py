# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""静态首页与资源指纹：``?v=`` 版本化与首页缓存失效判定。"""
from __future__ import annotations

import html as html_lib
import json
import re
from pathlib import Path
from typing import TypedDict

from lectora.utils.console import get_logger

_log = get_logger("webview")

_STATIC_DIR = Path(__file__).resolve().parent / "static"


class _IndexCache(TypedDict):
    """首页缓存：mtime 判自身、stamp 判 static/ 整体（任一文件变更都失效）。"""

    mtime: int | None
    stamp: int | None
    text: str


_INDEX_CACHE: _IndexCache = {"mtime": None, "stamp": None, "text": ""}


_STATIC_REF_RE = re.compile(r"/static/([A-Za-z0-9_./\-]+)")
_IMPORT_MAP_PLACEHOLDER = "__LECTORA_IMPORT_MAP__"


def _static_stamp() -> int:
    """static/ 下所有文件的最晚 mtime（首页缓存指纹：任一文件变都要重新生成）。

    扫全目录而不是固定几个文件：首页里嵌着每个被引用文件的 ``?v=<mtime>``，
    指纹只看部分文件的话，改了没被看住的那个文件，首页就会继续吐旧版本号
    —— 浏览器拿旧脚本配新页面，正是这个指纹要消灭的错配。
    """
    stamp = 0
    for p in _STATIC_DIR.rglob("*"):
        try:
            stamp = max(stamp, p.stat().st_mtime_ns)
        except OSError:
            continue
    return stamp


def _module_import_map() -> dict[str, str]:
    """模块逻辑说明符 → 带 ``?v=`` 的静态地址。

    模块内部的 import 说明符无法由首页正则改写，版本号必须随首页下发的
    import map 一起给；否则模块文件被缓存后仍会按旧依赖图加载。
    """
    app_dir = _STATIC_DIR / "app"
    if not app_dir.is_dir():
        return {}
    mapping: dict[str, str] = {}
    for p in sorted(app_dir.rglob("*.js")):
        rel = p.relative_to(_STATIC_DIR).as_posix()
        try:
            v = p.stat().st_mtime_ns
        except OSError:
            continue
        mapping[rel] = f"/static/{rel}?v={v}"
    return mapping


def _import_map_script() -> str:
    """生成 import map 的 script 内容（含 ``</script>`` 转义）。"""
    text = json.dumps({"imports": _module_import_map()}, ensure_ascii=False)
    return text.replace("</", "<\\/")


def _versioned_index(text: str) -> str:
    """给 ``/static/xxx`` 引用加 ``?v=<mtime>`` 并注入模块 import map。

    否则长期开着的标签页 / 浏览器缓存会「旧脚本配新首页」（或反之），
    表现为面板打开了却内容空白这类极难查的错配。带上版本号后，
    每次刷新都按当前文件取用，天然不会错配。
    """
    def repl(m: "re.Match[str]") -> str:
        rel = m.group(1)
        try:
            v = int((_STATIC_DIR / rel).stat().st_mtime_ns)
        except OSError:
            return m.group(0)
        return f"/static/{rel}?v={v}"

    # import map 内的地址已自带版本号，必须排在通用替换之后，避免重复追加。
    text = _STATIC_REF_RE.sub(repl, text)
    return text.replace(_IMPORT_MAP_PLACEHOLDER, _import_map_script())


def _index_page() -> str:
    """读取静态首页；读不到时返回可读的错误页，不裸抛。"""
    p = _STATIC_DIR / "index.html"
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        _log.error("静态首页不可读：%s", p)
        return "<!DOCTYPE html><meta charset=utf-8><title>reader</title>" \
               "<p>静态资源缺失：static/index.html 不可读"
    stamp = _static_stamp()
    try:
        if _INDEX_CACHE["mtime"] != mt or _INDEX_CACHE["stamp"] != stamp:
            _INDEX_CACHE["text"] = _versioned_index(
                p.read_text(encoding="utf-8"))
            _INDEX_CACHE["mtime"] = mt
            _INDEX_CACHE["stamp"] = stamp
    except (OSError, UnicodeDecodeError) as e:
        _log.error("静态首页读取失败：%s", e)
        return "<!DOCTYPE html><meta charset=utf-8><title>reader</title>" \
               f"<p>静态资源读取失败：{html_lib.escape(str(e))}"
    return _INDEX_CACHE["text"]
