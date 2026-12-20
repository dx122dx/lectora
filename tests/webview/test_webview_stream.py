# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""NDJSON 流式通道：首行 total、逐条条目、末行 done、鉴权优先。

流式协议（本仓默认 HTTP/1.0）：

- 未授权 / 路径不合法 → **仍是普通 JSON** 401 / 403 / 404，不进入流
  （鉴权只在 ``resolve`` 内发生，成功后才写第一字节）；
- 首行 ``{"total": N}``（``/api/tree`` 为 ``{"root": …, "total": N}``）；
- 随后每行一个条目（与 ``ChildrenView.children`` / ``SearchHit`` 同构）；
- 末行 ``{"done": true}``；响应不写 ``Content-Length``，靠
  ``Connection: close`` 界定消息体。
"""
from __future__ import annotations

import json
import threading
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from tests.support import make_config, make_library
from lectora.components.content.library import Library
from lectora.components.config import AppConfig
from lectora.webview.server import ExportServer
from lectora.core.session import Session
from tests._paths import SRC
from lectora.components.security.component import SecurityComponent

pytestmark = pytest.mark.e2e

_STATIC = SRC / "lectora" / "webview" / "static"


def _get(srv, path: str, *, token: str = ""):
    """GET 并返回 ``(status, headers, body)``。"""
    host, port = srv.server_address[:2]
    headers = {"Cookie": f"lgqm_token={token}"} if token else {}
    req = Request(f"http://{host}:{port}{path}", headers=headers)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers, resp.read()
    except HTTPError as e:
        return e.code, e.headers, e.read()


def _stream(srv, path: str, *, token: str = "") -> tuple:
    """GET 流式端点并解析成 ``(status, headers, [每行 dict])``。"""
    code, headers, body = _get(srv, path, token=token)
    lines = []
    if code == 200:
        for raw in body.decode("utf-8").splitlines():
            if raw.strip():
                lines.append(json.loads(raw))
    return code, headers, lines


@pytest.fixture
def env(tmp_path, app_env, root_token):
    """最小 content/：``卷A/``（1/2/10 三章）+ 根下 ``test.md``。"""
    content = tmp_path / "content"
    content.mkdir()
    (content / "_index.md").write_text(
        "---\ntitle: 根\ntype: volume\n---\n", encoding="utf-8")
    (content / "test.md").write_text(
        "---\ntitle: 测试章节\n---\n正文\n", encoding="utf-8")
    vol = content / "卷A"
    vol.mkdir()
    (vol / "_index.md").write_text(
        "---\ntitle: 卷一\ntype: volume\n---\n", encoding="utf-8")
    for name, title in (("1", "第一章"), ("2", "第二章"), ("10", "第十章")):
        (vol / f"{name}.md").write_text(
            f"---\ntitle: {title}\n---\n正文\n", encoding="utf-8")

    config = make_config(root=tmp_path)
    lib = make_library(config)

    from lectora.components.security import DEFAULT_PERMISSIONS
    setattr(lib, "_test_token", str(Session.current().get[SecurityComponent]().derive(
        root_token, DEFAULT_PERMISSIONS, note="stream-test")))

    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()
    app_env(assets=lib.assets_dir, content=content, data=tmp_path / "data",
            tasks=tasks_dir, lib=lib, config=config)

    srv = ExportServer(("127.0.0.1", 0), lib, tasks_dir)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv, lib, content
    srv.shutdown()
    srv.server_close()


class TestStreamProtocol:
    def test_no_cookie_is_plain_json_401(self, env):
        """未授权不进入流：普通 JSON 401（没有 total / done 行）。"""
        srv, _, _ = env
        code, headers, body = _get(srv, "/api/node?path=")
        assert code == 401
        assert "ndjson" not in (headers.get("Content-Type") or "")
        assert json.loads(body.decode("utf-8"))["error"]
        assert b'"done"' not in body

    def test_headers_are_stream_shaped(self, env):
        """不写 Content-Length：HTTP/1.0 由 Connection: close 界定消息体。"""
        srv, lib, _ = env
        code, headers, _ = _get(srv, "/api/node?path=",
                                token=lib._test_token)
        assert code == 200
        assert headers.get("Content-Type", "").startswith(
            "application/x-ndjson")
        assert headers.get("Content-Length") is None
        assert (headers.get("Connection") or "").lower() == "close"
        assert headers.get("Cache-Control") == "no-store"

    def test_node_total_and_done(self, env):
        srv, lib, _ = env
        code, _, lines = _stream(srv, "/api/node?path=",
                                 token=lib._test_token)
        assert code == 200
        assert lines[0] == {"total": 2}        # 卷A + test.md
        assert lines[-1] == {"done": True}

    def test_node_items_match_children(self, env):
        """流式逐条产出与 ``Library.children`` 同构、同序（自然序）。"""
        srv, lib, _ = env
        _, _, lines = _stream(srv, f"/api/node?path={quote('卷A')}",
                              token=lib._test_token)
        items = lines[1:-1]
        assert [x["path"] for x in items] == ["卷A/1", "卷A/2", "卷A/10"]
        assert items == lib.children("卷A")["children"]
        assert lines[0]["total"] == len(items)

    def test_node_offset_resume(self, env):
        """断线续传：offset/limit 只决定「从哪继续」，total 仍是全量。"""
        srv, lib, _ = env
        _, _, lines = _stream(
            srv, f"/api/node?path={quote('卷A')}&offset=1&limit=1",
            token=lib._test_token)
        assert lines[0] == {"total": 3}
        assert [x["path"] for x in lines[1:-1]] == ["卷A/2"]

    def test_tree_head_has_root(self, env):
        srv, lib, _ = env
        _, _, lines = _stream(srv, "/api/tree", token=lib._test_token)
        assert lines[0]["root"]["kind"] == "dir"
        assert lines[0]["root"]["title"] == "根"
        assert lines[0]["total"] == len(lines[1:-1])
        assert lines[-1] == {"done": True}

    def test_search_stream(self, env):
        """命中边扫边出：首行报不出总数，总数由 ``done`` 之前的尾行补发。"""
        srv, lib, _ = env
        _, _, lines = _stream(srv, f"/api/search?q={quote('第')}",
                              token=lib._test_token)
        assert lines[0] == {"total": None}
        assert all(x["kind"] == "md" for x in lines[1:-2])
        assert len(lines[1:-2]) == 3
        assert lines[-2] == {"total": 3}
        assert lines[-1] == {"done": True}

    def test_search_empty_stream(self, env):
        srv, lib, _ = env
        _, _, lines = _stream(srv, "/api/search?q=", token=lib._test_token)
        assert lines == [{"total": 0}, {"done": True}]

    def test_node_missing_path_is_json_404(self, env):
        srv, lib, _ = env
        code, headers, _ = _get(srv, "/api/node?path=nosuch",
                                token=lib._test_token)
        assert code == 404
        assert "ndjson" not in (headers.get("Content-Type") or "")

    def test_node_traversal_is_json_403(self, env):
        srv, lib, _ = env
        code, headers, body = _get(srv, "/api/node?path=..%2Fetc",
                                   token=lib._test_token)
        assert code == 403
        assert json.loads(body.decode("utf-8"))["error"]


class TestStreamErrorLine:
    """流**已经开写之后**才出错：已发的行保留，末尾补一行错误行。

    与「写第一字节之前失败」（401/403/404 走普通 JSON，见 TestStreamProtocol）
    是两条不同的路径：那时响应头还没发出去，现在只能靠一行 error 收尾。
    """

    def test_partial_output_then_error_line(self, env, monkeypatch):
        srv, lib, _ = env
        orig = Library._iter_nodes

        def flaky(self, rel, offset=0, limit=0):
            gen = orig(self, rel, offset, limit)
            yield next(gen)                    # 先正常发一条
            raise RuntimeError("boom")         # 第二条就炸

        monkeypatch.setattr(Library, "_iter_nodes", flaky)
        code, headers, lines = _stream(srv, f"/api/node?path={quote('卷A')}",
                                       token=lib._test_token)

        assert code == 200                     # 头已经发出去了，改不了状态码
        assert headers.get("Content-Type", "").startswith(
            "application/x-ndjson")
        assert lines[0] == {"total": 3}        # 首行 total 出自 count_children
        assert [x["path"] for x in lines[1:-1]] == ["卷A/1"]
        assert lines[-1] == {"error": "服务端内部错误"}
        assert {"done": True} not in lines     # 出错就没有 done 行


class TestTreeStreamUrl:
    """根目录流走 ``/api/tree``，offset 是**第一个**查询参数。

    回归：前端曾把根目录拼成 ``/api/tree&offset=0``（少了 ``?``）→ 服务端 404
    → 左树子层与根目录页永远显示「加载失败，点击重试」。
    """

    def test_built_js_uses_question_mark(self):
        text = "\n".join(p.read_text(encoding="utf-8")
                         for p in sorted((_STATIC / "assets").rglob("*.js")))
        assert text, "static/assets 下缺少构建产物"
        assert "/api/tree?offset=" in text
        assert "/api/tree&offset=" not in text

    def test_tree_offset_resume_accepted(self, env):
        srv, lib, _ = env
        code, _, lines = _stream(srv, "/api/tree?offset=1",
                                 token=lib._test_token)
        assert code == 200
        assert lines[0]["total"] == 2          # 卷A + test.md
        assert len(lines[1:-1]) == 1           # 从第 2 条继续
        assert lines[-1] == {"done": True}

    def test_tree_first_page(self, env):
        srv, lib, _ = env
        code, _, lines = _stream(srv, "/api/tree?offset=0",
                                 token=lib._test_token)
        assert code == 200
        assert lines[0]["root"]["kind"] == "dir"
        assert len(lines[1:-1]) == 2

    def test_missing_question_mark_is_404(self, env):
        """``/api/tree&offset=0`` 必须仍是不存在的路径（别宽恕它）。"""
        srv, lib, _ = env
        code, _, _ = _stream(srv, "/api/tree&offset=0",
                             token=lib._test_token)
        assert code == 404
