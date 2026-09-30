# -*- coding: utf-8 -*-
"""前端接线静态核对（本机无 node，只能核对两侧的字符串口径）。

只查两类"容易静默错位"的事：

    1. ``app.js`` 里 ``$('auth-…')`` 取的授权面板元素 id，必须真的在
       ``index.html`` 里（写错 id = 面板里少一块 / 按钮点了没反应）；
    2. ``app.js`` 里写死的 ``/api/…`` 端点，必须真的在 ``server.py`` 里有
       路由（写错端点 = 静默 404，页面上只表现为"功能没反应"）。
"""
from __future__ import annotations

import re
from pathlib import Path

_STATIC = Path(__file__).resolve().parent.parent / "src" / "static"


def _read(name: str) -> str:
    return (_STATIC / name).read_text(encoding="utf-8")


def test_auth_element_ids_exist():
    js, html = _read("app.js"), _read("index.html")
    ids = set(re.findall(r"\$\('(auth-[a-z0-9-]+|btn-auth)'\)", js))
    assert ids, "app.js 里找不到授权面板的元素引用"
    for el in sorted(ids):
        assert f'id="{el}"' in html, f"index.html 缺少元素 {el}"


def test_api_endpoints_have_routes():
    js = _read("app.js")
    server = (_STATIC.parent / "webview" / "server.py").read_text(
        encoding="utf-8")
    endpoints = sorted({m.strip("'") for m in re.findall(r"'/api/[a-z/]+'", js)})
    assert endpoints, "app.js 里找不到 /api 端点"
    for ep in endpoints:
        assert f'"{ep}"' in server, f"server.py 里没有路由 {ep}"


def test_renew_wiring():
    """续期链路的四处接线：按钮元素 / 事件绑定 / 端点 / 两个定时器。"""
    js, html = _read("app.js"), _read("index.html")
    assert 'id="auth-renew"' in html
    assert "$('auth-renew').addEventListener" in js
    assert "'/api/auth/renew'" in js
    assert "setInterval(renewAuth" in js
    assert "setInterval(watchAuthState" in js
    assert "visibilitychange" in js
