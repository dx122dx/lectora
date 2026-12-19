# -*- coding: utf-8 -*-
"""导出面板（static/app/domain/formats.js + /api/export）：行 ↔ 字段 ↔ 请求体键的口径。

不需要 Node：只查两件容易错位的事——
    1. 字段控件描述表里的行 id 都真的存在于 ``index.html``；
    2. 面板提交的每个请求体键，服务端 ``_do_post`` 都真的读
       （写错名 = 静默丢参数）。
"""
from __future__ import annotations

import re

from lectora.webview.static_assets import _STATIC_DIR

_FORMATS = _STATIC_DIR / "app" / "domain" / "formats.js"


def _read(name: str) -> str:
    return (_STATIC_DIR / name).read_text(encoding="utf-8")


def _server_src() -> str:
    """webview 包的全部源码文本（路由已分模块，扫整包才准）。"""
    pkg = _STATIC_DIR.parent
    return "\n".join(p.read_text(encoding="utf-8")
                     for p in sorted(pkg.glob("*.py")))


def _controls() -> list[tuple[str, str, str]]:
    """返回 (字段键, 所在行, 请求体键)。"""
    src = _FORMATS.read_text(encoding="utf-8")
    block = re.search(r"export const FIELD_CONTROLS=\{(.*?)\n\};", src, re.S)
    assert block, "formats.js 里找不到 FIELD_CONTROLS"
    out: list[tuple[str, str, str]] = []
    for m in re.finditer(r"^\s+(\w+):\s*\{([^}]*)\}", block.group(1), re.M):
        key, body = m.group(1), m.group(2)
        row_m = re.search(r"row:'([a-z-]+)'", body)
        assert row_m, f"{key} 缺少 row"
        param_m = re.search(r"param:'([a-z_]+)'", body)
        out.append((key, row_m.group(1), param_m.group(1) if param_m else key))
    return out


def test_rows_have_elements():
    html = _read("index.html")
    rows = {row for _, row, _ in _controls()}
    assert rows, "FIELD_CONTROLS 为空"
    for row in sorted(rows):
        assert f'id="{row}"' in html, f"index.html 缺少行 {row}"


def test_payload_keys_are_read_by_server():
    server = _server_src()
    controls = _controls()
    assert controls, "FIELD_CONTROLS 为空"
    for key, _row, payload_key in controls:
        assert f'payload.get("{payload_key}")' in server, \
            f"服务端不读请求体的 {payload_key!r}（来自字段 {key}）"


def test_control_kinds_are_all_handled():
    src = _FORMATS.read_text(encoding="utf-8")
    kinds = set(re.findall(r"kind:'(\w+)'", src))
    assert kinds, "FIELD_CONTROLS 里没有 kind"
    for kind in sorted(kinds):
        assert f"case '{kind}':" in src, f"fieldValue 未处理控件类型 {kind}"
