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


#: 渲染产出的类名里**不需要**自带 CSS 规则的（其余必须能在 style.css 找到）：
#: - ``language-xxx``：代码块语言标记，样式由 ``pre code`` 统一承载；
#: - ``footnote``：注区条目的定位钩子（样式走 ``.footnotes`` / ``.footnotes p``）。
_STYLE_EXEMPT = {"footnote"}


def test_markdown_structure_classes_have_styles():
    """md 层渲染出的结构类名，前端要么有规则、要么显式声明无需规则。

    这条守的是「渲染器加了新结构、CSS 忘了跟」这类静默错位：类名对不上时
    页面不会报错，只会看起来没生效。
    """
    from src.markdown import offline_image, parse_safe, render_html

    class _NullStore:
        def local(self, src, token="", *, allow_download=True):
            return None

    sample = ("| A | B |\n| --- | --- |\n| a1 | b1 |\n\n"
              "- [ ] 待办\n\n"
              "```py\nprint(1)\n```\n\n"
              "正文[^1]\n\n[^1]: 注文\n\n"
              "![插图](get://assets/cache/x.png)\n")
    html_out = render_html(parse_safe(sample),
                           images=offline_image(_NullStore()))
    names = {c for m in re.findall(r'class="([^"]+)"', html_out)
             for c in m.split()}
    assert names, "渲染产物里没有 class —— 选择器核对失效"

    css = _read("style.css")
    for name in sorted(names):
        if name in _STYLE_EXEMPT or name.startswith("language-"):
            continue
        assert f".{name}" in css, f"style.css 缺少 .{name} 规则"


def test_legacy_markdown_contract_kept():
    """旧协议只加不删：缺图占位类名与站内跳转协议仍留在前端。"""
    css, js = _read("style.css"), _read("app.js")
    assert ".img-missing" in css
    assert "img-missing" in js                 # onerror 兜底仍在
    assert "a[data-vfs-path]" in js            # 站内跳转委托仍在
    assert "dataset.vfsPath" in js and "dataset.vfsKind" in js
