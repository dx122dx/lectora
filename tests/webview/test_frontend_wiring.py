# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""前端接线静态核对（本机无 node，只能核对两侧的字符串口径）。

只查两类"容易静默错位"的事：

    1. 前端模块里 ``$('auth-…')`` 取的授权面板元素 id，必须真的在
       ``index.html`` 里（写错 id = 面板里少一块 / 按钮点了没反应）；
    2. 前端模块里写死的 ``/api/…`` 端点，必须真的在 webview 包里有
       路由（写错端点 = 静默 404，页面上只表现为"功能没反应"）。
"""
from __future__ import annotations

import re

from tests._paths import SRC

_STATIC = SRC / "lectora" / "webview" / "static"


def _read(name: str) -> str:
    return (_STATIC / name).read_text(encoding="utf-8")


def _js_all() -> str:
    """static/app 下全部前端模块的文本（按目录排序拼接）。"""
    return "\n".join(p.read_text(encoding="utf-8")
                     for p in sorted((_STATIC / "app").rglob("*.js")))


def test_auth_element_ids_exist():
    js, html = _js_all(), _read("index.html")
    ids = set(re.findall(r"\$\('(auth-[a-z0-9-]+|btn-auth)'\)", js))
    assert ids, "app.js 里找不到授权面板的元素引用"
    for el in sorted(ids):
        assert f'id="{el}"' in html, f"index.html 缺少元素 {el}"


def test_api_endpoints_have_routes():
    js = _js_all()
    server = _server_src()
    endpoints = sorted({m for m in re.findall(r"(?<=')/api/[a-z/]+", js)})
    assert endpoints, "app.js 里找不到 /api 端点"
    for ep in endpoints:
        assert f'"{ep}"' in server, f"server.py 里没有路由 {ep}"


def test_renew_wiring():
    """续期链路的四处接线：按钮元素 / 事件绑定 / 端点 / 两个定时器。"""
    js, html = _js_all(), _read("index.html")
    assert 'id="auth-renew"' in html
    assert "addEventListener('click', renewAuthManual)" in js
    assert "'/api/auth/renew'" in js
    assert "setInterval(()=>{ auth.renew(); }, AUTH_RENEW_MS)" in js
    assert "setInterval(()=>{ auth.watch(); }, AUTH_WATCH_MS)" in js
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
    from lectora.lib.markdown import offline_image, parse_safe, render_html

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
    css, js = _read("style.css"), _js_all()
    assert ".img-missing" in css
    assert "img-missing" in js                 # onerror 兜底仍在
    assert "a[data-vfs-path]" in js            # 站内跳转委托仍在
    assert "dataset.vfsPath" in js and "dataset.vfsKind" in js


# --------------------------------------------------------------------------- #
# 流式渲染链路（app.js ↔ server.py）
#
# 这一段守的是「有实现、但没人守」的部分：符号被改名 / 条件被写反 / 行协议与
# 服务端脱节时，页面不会报错，只会表现为「列表转圈」「计数永远 pending」。
# 本机无 node，只做文本级核对（符号存在 + 关键条件字符串存在），不解析 JS。
# --------------------------------------------------------------------------- #

def _server_src() -> str:
    """webview 包的全部源码文本。

    路由与工具已按领域分模块，扫单个文件会漏掉搬到别处的端点与协议标记。
    """
    pkg = _STATIC.parent
    return "\n".join(p.read_text(encoding="utf-8")
                     for p in sorted(pkg.glob("*.py")))


#: 流式链路的骨架符号：少一个就是整块功能失效（缓存 / 续拉 / 视口 / 定位 / 计数）。
_STREAM_SYMBOLS = (
    "readNdjson", "NODE_CACHE", "FEEDS", "FEED_IO", "FEED_BATCH",
    "nodeFeedKey", "nodeUrl", "ensureNodeStream",
    "pumpStream", "notifyStream", "feedObserver", "renderFeed", "makeFeed",
    "revealInTree", "ensureChildNode",
    "makeCountWatcher", "scheduleCounts", "flushCounts",
    "renderDirPage",
)


def test_stream_pipeline_symbols_exist():
    js = _js_all()
    missing = [name for name in _STREAM_SYMBOLS if name not in js]
    assert not missing, f"app.js 缺少流式链路符号：{missing}"


def test_stream_row_protocol_matches_server():
    """逐行解析的判定键必须与 server.py 写出的行一致（head / 条目 / done / error）。"""
    js, server = _js_all(), _server_src()

    # 服务端：ndjson 内容类型 + 末行 done + 出错行（固定文案）
    assert "application/x-ndjson" in server
    assert '{"done": True}' in server
    assert '{"error": "服务端内部错误"}' in server

    # 前端：读行 → 出错行抛错 / done 跳过 / 首行（total|root）走 onHead
    assert "r.body.getReader()" in js
    assert "typeof obj.error==='string'" in js
    assert "if(obj.done) continue;" in js
    assert "obj.total!==undefined||obj.root!==undefined" in js
    assert "cb.onHead" in js and "cb.onItem" in js


def test_stream_resume_dedupe_and_count_wiring():
    """续拉偏移 / 在途去重 / 视口续载 / 计数懒求值这四处的关键条件。"""
    js, server = _js_all(), _server_src()

    # 续传按「已收条数」当 offset；同一 key 在途时不并发第二条流
    assert "st.build(st.items.length)" in js
    assert "!st.done&&!st.running" in js
    # 视口（滚动哨兵）触发下一批
    assert "new IntersectionObserver" in js
    assert "rootMargin:'400px 0px'" in js
    # 根流与非根流的 URL 拼接（根必须是第一个查询参数）
    assert "'/api/tree?offset='" in js
    assert "'/api/node?path='+encodeURIComponent(path)+'&offset='" in js
    # 计数懒求值：进视口才入队 → 120ms 合并 → 批量打 /api/count
    assert '[data-count="pending"]' in js
    assert "setTimeout(flushCounts,120)" in js
    assert "'/api/count?'" in js and "paths=" in js
    assert "data.counts" in js
    assert "`${c} 篇`" in js                    # 目录行显示成「N 篇」
    assert '"counts"' in server                 # 服务端按 {"counts": {rel: N}} 回


def test_tree_reveal_renders_rows_before_target():
    """定位章节时**不能**靠跳 ``shown`` 抵达目标。

    若直接 ``feed.shown=idx+1``（把「已渲染到第几条」直接跳到目标），渲染
    只从 ``shown`` 往后追加 → 目标之前的条目永远不会被渲染出来。现象：树
    还没展开就打开 1001/0005，左侧只剩 1001/0006 之后的章节。
    """
    js = _js_all()
    assert "function renderUpTo(" in js          # 补渲染的公共入口
    assert "renderUpTo(feed,st," in js           # 定位走它，而不是跳 shown
    assert "feed.shown=idx+1" not in js
    assert "renderUpTo(f,st," in js              # 滚动续载也复用同一入口


def test_task_page_wiring():
    """任务页元素、模块与动态表单链路必须两侧对得上。"""
    js, html = _js_all(), _read("index.html")
    ids = (
        "tasks-page", "btn-tasks", "btn-back-reader", "tasks-summary",
        "task-type-select", "task-form", "task-form-msg",
        "task-search", "task-kind-filter", "task-state-filter",
        "btn-task-refresh", "task-list", "task-list-empty",
        "task-list-msg", "content-picker", "picker-list",
        "picker-selected", "picker-ok", "picker-cancel", "picker-clear",
    )
    for el in ids:
        assert f'id="{el}"' in html, f"index.html 缺少任务页元素 {el}"
    assert "createTasksPage" in js and "createTaskForm" in js
    assert "createContentPicker" in js
    assert "'/api/task-types/schema'" in js
    assert "'/api/tasks'" in js and "'/api/tasks/cancel'" in js
    assert "'/api/tasks/delete'" in js
    # 旧导出浮层与提交链路已移除
    assert "/api/export" not in js
    assert "#btn-export" not in html and "btn-export" not in js
    assert "selbox" not in js and "selbox" not in html
    assert "task-type-select" in js and "data-field" in js
    assert '<form id="task-form"' in html


def test_expiry_chip_follows_max_ttl():
    """过期徽标按**最大期限**显示（单次有效期会随自动续期不断前移）。"""
    js = _js_all()
    assert "function expChip(ts,cap)" in js
    assert "renew.max_expires_at" in js          # 上限取自服务端续期策略
    assert "最长 ${days} 日后" in js              # 可续期时的文案口径
    assert "最长至: " in js                       # 悬停详情也给出绝对上限
