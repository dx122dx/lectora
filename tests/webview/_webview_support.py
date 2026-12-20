# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""WebView 测试的共享装置：HTTP 请求 helpers 与 ``env`` fixture。"""
from __future__ import annotations

import json
import threading
import time
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from tests.support import make_config, make_library
from lectora.components.content.library import Library
from lectora.core.session import Session
from lectora.components.config import AppConfig
from lectora.webview.assets import _collect_internal_uris
from lectora.webview.http_util import _json_safe
from lectora.webview.server import ExportServer
from lectora.webview.static_assets import _STATIC_DIR
from lectora.components.cli.component import CliComponent
from lectora.components.security.component import SecurityComponent

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

def _get(srv, path: str, *, token: str = ""):
    host, port = srv.server_address[:2]
    url = f"http://{host}:{port}{path}"
    headers = {}
    if token:
        headers["Cookie"] = f"lgqm_token={token}"
    req = Request(url, headers=headers)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except HTTPError as e:
        return e.code, e.read()


def _post(srv, path: str, *, token: str = "", body: bytes = b""):
    host, port = srv.server_address[:2]
    url = f"http://{host}:{port}{path}"
    headers = {}
    if token:
        headers["Cookie"] = f"lgqm_token={token}"
    req = Request(url, headers=headers, method="POST", data=body)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except HTTPError as e:
        return e.code, e.read()


def _post_headers(srv, path: str, *, token: str = "",
                  body: bytes = b"") -> tuple[int, Any]:
    """POST 并返回 ``(status, headers)``（断言 Set-Cookie 用）。"""
    host, port = srv.server_address[:2]
    headers = {"Cookie": f"lgqm_token={token}"} if token else {}
    req = Request(f"http://{host}:{port}{path}", method="POST", data=body,
                  headers=headers)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers
    except HTTPError as e:
        return e.code, e.headers


def _head(srv, path: str, *, token: str = ""):
    """HEAD 请求 → ``(status, headers, body)``。"""
    host, port = srv.server_address[:2]
    headers = {"Cookie": f"lgqm_token={token}"} if token else {}
    req = Request(f"http://{host}:{port}{path}", method="HEAD", headers=headers)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except HTTPError as e:
        return e.code, dict(e.headers), e.read()


def _cookie_token(set_cookie: str) -> str:
    """从 Set-Cookie 里取 ``lgqm_token`` 的值；没有 → ""。

    用 ``http.cookies.SimpleCookie`` 解析（服务端已改用同一套标准库）：
    值可能带引号（token 含 ``/``），取 ``morsel.value`` 即去引号后的原文。
    """
    jar = SimpleCookie()
    jar.load(set_cookie or "")
    morsel = jar.get("lgqm_token")
    return morsel.value if morsel is not None else ""


def _cfg_with_groups(tmp_path, groups, *, asking_code=None):
    """把 ``server.auth.groups``（可选 ``asking-code``）写进 config.json。"""
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    auth: dict = {"groups": groups}
    if asking_code is not None:
        auth["asking-code"] = asking_code
    (data / "config.json").write_text(
        json.dumps({"server": {"auth": auth}}, ensure_ascii=False),
        encoding="utf-8")
    return make_config(root=tmp_path)


def _json_any(srv, path: str, *, token: str = "") -> tuple[int, Any]:
    """GET 并解析任意 JSON；解析失败即测试 fail。"""
    code, body = _get(srv, path, token=token)
    try:
        return code, json.loads(body.decode("utf-8"))
    except Exception:
        pytest.fail(f"_json_any 解析失败 {path}: {body[:200]!r}")


def _json_dict(srv, path: str, *, token: str = "") -> tuple[int, dict]:
    """GET 并解析为 dict；顶层非 dict 即测试 fail。"""
    code, data = _json_any(srv, path, token=token)
    assert isinstance(data, dict), \
        f"_json_dict 顶层非 dict {path}: {type(data).__name__}"
    return code, data


def _ndjson(srv, path: str, *, token: str = "") -> tuple[int, list]:
    """GET 流式端点并解析 NDJSON：返回 ``(status, [每行 dict])``。"""
    code, body = _get(srv, path, token=token)
    lines: list = []
    if code == 200:
        try:
            lines = [json.loads(x)
                     for x in body.decode("utf-8").splitlines() if x]
        except Exception:
            pytest.fail(f"_ndjson 解析失败 {path}: {body[:200]!r}")
    return code, lines


def _patch_ask(monkeypatch, *, answer: bool, delay: float = 0.0) -> dict:
    """把授权模块里的 ``ask_code`` 换成计数器版（可加延迟，便于并发压测）。"""
    import lectora.webview.auth as _auth

    calls: dict = {"n": 0, "codes": [], "shown": []}

    def fake(title, lines=None, code="", **kw):
        calls["n"] += 1
        calls["codes"].append(code)
        calls["shown"].append(bool(kw.get("shown", True)))
        if delay:
            time.sleep(delay)
        return answer

    monkeypatch.setattr(_auth, "ask_code", fake)
    return calls


def _patch_confirm(monkeypatch, *, answer: bool) -> dict:
    """把授权模块里的 ``ask_confirm`` 换成计数器版（核对码位数 = 0 的 y/N 路径）。"""
    import lectora.webview.auth as _auth

    calls = {"n": 0}

    def fake(title, lines=None):
        calls["n"] += 1
        return answer

    monkeypatch.setattr(_auth, "ask_confirm", fake)
    return calls


def _auth_body(groups=None, *, code: str = "123456",
               client: str = "test-client") -> bytes:
    """构造 ``/api/auth/request`` 请求体（6 位人工核对码 + 客户端标识）。"""
    body: dict = {"code": code, "client_id": client}
    if groups is not None:
        body["groups"] = groups
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def _concurrent_posts(srv, n: int, body: bytes) -> list:
    """并发发 n 个授权申请，返回各自的状态码（按发起顺序）。"""
    out: list = [None] * n

    def worker(i: int) -> None:
        try:
            out[i] = _post(srv, "/api/auth/request", body=body)[0]
        except Exception as e:  # noqa: BLE001
            out[i] = repr(e)

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=15)
    return out


@pytest.fixture
def env(tmp_path, app_env, root_token):
    content = tmp_path / "content"
    content.mkdir()
    (content / "_index.md").write_text(
        "---\ntitle: 根\ndescription: 根目录说明\ntype: volume\n---\n",
        encoding="utf-8")
    (content / "test.md").write_text(
        "---\ntitle: 测试章节\nauthor: 李四\n---\n正文\n",
        encoding="utf-8")

    config = make_config(root=tmp_path)
    lib = make_library(config)

    # 供测试使用的浏览器会话 token（模拟 cookie）：由 ROOT 派生
    from lectora.components.security import DEFAULT_PERMISSIONS
    setattr(lib, "_test_token", str(Session.current().get[SecurityComponent]().derive(
        root_token, DEFAULT_PERMISSIONS, note="test",
    )))
    # 真实签发的浏览器 token：默认权限 + required 组（manage）——
    # `_AuthGate._mint` 就是这么拼的；`_test_token` 只用于"缺 @self"的负例。
    from lectora.components.config import DEFAULT_AUTH_GROUPS
    _required = [p for spec in DEFAULT_AUTH_GROUPS.values()
                 if spec.get("type") == "required"
                 for p in spec.get("permission") or []]
    setattr(lib, "_browser_token", str(Session.current().get[SecurityComponent]().derive(
        root_token, tuple(dict.fromkeys(tuple(DEFAULT_PERMISSIONS)
                                       + tuple(_required))),
        note="browser",
    )))
    # 带「授权管理」权限（内置 manage 组）的 token：查看 / 撤销自身
    setattr(lib, "_manage_token", str(Session.current().get[SecurityComponent]().derive(
        root_token, ["get://security/tokens/*/@self"],
        name="manage", note="manage")))

    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()

    # core 层环境（含 assets / lib / config）：HTTP 请求跑在别的线程，
    # 靠进程级回退可见
    app_env(assets=lib.assets_dir, content=content, data=tmp_path / "data",
            tasks=tasks_dir, lib=lib, config=config)

    # 浏览器 token 的签发父身份 = 管理身份（与生产 serve 一致）
    parent = Session.current().get[CliComponent]()._token
    srv = ExportServer(("127.0.0.1", 0), lib, tasks_dir, parent_token=parent)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv, lib, tmp_path
    srv.shutdown()
    srv.server_close()
