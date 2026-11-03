# -*- coding: utf-8 -*-
"""导出面板（static + /api/formats）：行 ↔ 选项键 的静态口径。

不需要 Node：只查两件容易错位的事——
    1. `app.js` 的 `ROW_KEYS` 里每个行 id 都真的存在于 `index.html`；
    2. 前端请求体里的每个选项键，服务端 `_do_post` 都真的读（写错名 = 静默丢参数）。
"""
from __future__ import annotations

import re

from lectora.webview.static_assets import _STATIC_DIR


def _read(name: str) -> str:
    return (_STATIC_DIR / name).read_text(encoding="utf-8")


def _js_all() -> str:
    """static/ 下全部前端脚本的文本（已拆成多个按序加载的 script）。"""
    return "\n".join(p.read_text(encoding="utf-8")
                     for p in sorted(_STATIC_DIR.glob("*.js")))


def _server_src() -> str:
    """webview 包的全部源码文本（路由已分模块，扫整包才准）。"""
    pkg = _STATIC_DIR.parent / "webview"
    return "\n".join(p.read_text(encoding="utf-8")
                     for p in sorted(pkg.glob("*.py")))


def test_row_keys_have_rows():
    js = _js_all()
    html = _read("index.html")
    block = re.search(r"const ROW_KEYS=\{(.*?)\n\};", js, re.S)
    assert block, "app.js 里找不到 ROW_KEYS"
    rows = re.findall(r"'(row-[a-z-]+)':", block.group(1))
    assert rows, "ROW_KEYS 为空"
    for row in rows:
        assert f'id="{row}"' in html, f"index.html 缺少行 {row}"


def test_payload_keys_are_read_by_server():
    js = _js_all()
    server = _server_src()
    block = re.search(r"const OPT=\{(.*?)\n  \};", js, re.S)
    assert block, "app.js 里找不到 OPT 表"
    keys = re.findall(r"^\s+(\w+):\(\)=>", block.group(1), re.M)
    assert keys, "OPT 为空"
    for key in keys:
        assert f'payload.get("{key}")' in server, \
            f"服务端不读请求体的 {key!r}"
