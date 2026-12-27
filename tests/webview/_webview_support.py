# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置 webview 插件测试支撑：HTTP helpers、授权询问替身与测试服务器。"""
from __future__ import annotations

import json
import sys
import threading
import time
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import pytest

from tests._paths import ROOT
from tests.support import make_config, make_library
from lectora.components.config.component import ConfigComponent
from lectora.components.content.library import Library
from lectora.components.plugin.component import PluginRegistryComponent
from lectora.components.security import TokenLike, TokenStr
from lectora.core.session import Session

_PLUGIN_ROOT = ROOT / "src" / "lectora" / "builtin_plugins" / "lectora.webview"
if str(_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_ROOT))

import webview.http_util as HU  # noqa: E402  # pyright: ignore[reportMissingImports]
import webview.server as WS  # noqa: E402  # pyright: ignore[reportMissingImports]
from webview.server import ExportServer  # noqa: E402  # pyright: ignore[reportMissingImports]
from webview.settings import DEFAULT_AUTH_GROUPS, parse_settings  # noqa: E402  # pyright: ignore[reportMissingImports]

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _request(srv, path: str, *, token: str = "", method: str = "GET",
             body: bytes = b"", gateway_header: bool = True
             ) -> tuple[int, Any, bytes]:
    host, port = srv.server_address[:2]
    headers = {"Cookie": f"lgqm_token={token}"} if token else {}
    if body:
        headers["Content-Type"] = "application/json"
    if gateway_header and path.startswith("/api/uri"):
        headers["X-Requested-With"] = "LectoraWebview"
    req = Request(f"http://{host}:{port}{path}", headers=headers,
                  method=method, data=body if body else None)
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers, resp.read()
    except HTTPError as e:
        return e.code, e.headers, e.read()


def _get(srv, path: str, *, token: str = "",
         gateway_header: bool = True) -> tuple[int, bytes]:
    code, _headers, body = _request(srv, path, token=token,
                                    gateway_header=gateway_header)
    return code, body


def _post(srv, path: str, *, token: str = "",
          body: bytes = b"") -> tuple[int, bytes]:
    code, _headers, data = _request(srv, path, token=token, method="POST",
                                    body=body)
    return code, data


def _post_headers(srv, path: str, *, token: str = "",
                  body: bytes = b"") -> tuple[int, Any]:
    code, headers, _body = _request(srv, path, token=token, method="POST",
                                    body=body)
    return code, headers


def _json_any(srv, path: str, *, token: str = "") -> tuple[int, Any]:
    code, body = _get(srv, path, token=token)
    try:
        return code, json.loads(body.decode("utf-8"))
    except Exception:
        pytest.fail(f"JSON 解析失败 {path}: {body[:200]!r}")


def _json_dict(srv, path: str, *, token: str = "") -> tuple[int, dict]:
    code, data = _json_any(srv, path, token=token)
    assert isinstance(data, dict), f"顶层非 dict {path}: {type(data).__name__}"
    return code, data


def _cookie_token(set_cookie: str) -> str:
    jar = SimpleCookie()
    jar.load(set_cookie or "")
    morsel = jar.get(HU.COOKIE_NAME)
    return morsel.value if morsel is not None else ""


def _uri_url(uri: str, params: dict[str, Any] | None = None) -> str:
    inner = uri
    if params:
        inner += ("&" if "?" in inner else "?") + urlencode(params)
    return "/api/uri?uri=" + quote(inner, safe="")


def _gateway_get(srv, uri: str, *, token: str = "",
                 params: dict[str, Any] | None = None
                 ) -> tuple[int, bytes]:
    return _get(srv, _uri_url(uri, params), token=token)


def _gateway_json(srv, uri: str, *, token: str = "",
                  params: dict[str, Any] | None = None
                  ) -> tuple[int, Any]:
    code, body = _gateway_get(srv, uri, token=token, params=params)
    try:
        return code, json.loads(body.decode("utf-8"))
    except Exception:
        pytest.fail(f"网关 JSON 解析失败 {uri}: {body[:200]!r}")


def _gateway_post(srv, uri: str, params: dict[str, Any] | None = None, *,
                  token: str = "") -> tuple[int, bytes]:
    body = json.dumps({"uri": uri, "params": params or {}},
                      ensure_ascii=False).encode("utf-8")
    return _post(srv, "/api/uri", token=token, body=body)


def _gateway_post_json(srv, uri: str, params: dict[str, Any] | None = None, *,
                       token: str = "") -> tuple[int, Any]:
    code, body = _gateway_post(srv, uri, params, token=token)
    try:
        return code, json.loads(body.decode("utf-8"))
    except Exception:
        pytest.fail(f"网关 POST JSON 解析失败 {uri}: {body[:200]!r}")


def _ndjson(srv, path: str, *, token: str = "") -> tuple[int, list]:
    code, body = _get(srv, path, token=token)
    lines: list = []
    if code == 200:
        lines = [json.loads(x) for x in body.decode("utf-8").splitlines() if x]
    return code, lines


def _auth_modules():
    import webview.auth as _auth  # pyright: ignore[reportMissingImports]

    mods = [_auth]
    session = Session.maybe_current()
    if session is not None:
        reg = session.maybe[PluginRegistryComponent]()
        if reg is not None and "lectora.webview" in reg.roots:
            mod = reg.roots["lectora.webview"].import_module("webview.auth")
            if mod is not _auth:
                mods.append(mod)
    return mods


def _patch_ask(monkeypatch, *, answer: bool, delay: float = 0.0) -> dict:
    calls: dict = {"n": 0, "codes": [], "shown": [], "lines": []}

    def fake(title, lines=None, code="", **kw):
        calls["n"] += 1
        calls["codes"].append(code)
        calls["shown"].append(bool(kw.get("shown", True)))
        calls["lines"].append(lines)
        if delay:
            time.sleep(delay)
        return answer

    for auth in _auth_modules():
        monkeypatch.setattr(auth, "ask_code", fake)
    return calls


def _patch_confirm(monkeypatch, *, answer: bool) -> dict:
    calls = {"n": 0}

    def fake(title, lines=None):
        calls["n"] += 1
        return answer

    for auth in _auth_modules():
        monkeypatch.setattr(auth, "ask_confirm", fake)
    return calls


def _auth_body(groups: list[str] | None = None, *, code: str = "123456",
               client: str = "test-client") -> bytes:
    body: dict[str, Any] = {"code": code, "client_id": client}
    if groups is not None:
        body["groups"] = groups
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def _make_server(settings: dict[str, Any] | None = None):
    from lectora.components.cli.component import CliComponent

    session = Session.current()
    session.get[ConfigComponent]()
    reg = session.get[PluginRegistryComponent]()
    server_mod = reg.roots["lectora.webview"].import_module("webview.server")
    parent = session.get[CliComponent]()._token
    return server_mod.ExportServer(
        ("127.0.0.1", 0), session=session,
        settings=parse_settings(settings or {}), parent_token=parent)


@pytest.fixture
def env(tmp_path, app_env, root_token):
    content = tmp_path / "content"
    content.mkdir(exist_ok=True)
    (content / "_index.md").write_text(
        "---\ntitle: 根\ndescription: 根目录说明\ntype: volume\n---\n",
        encoding="utf-8")
    (content / "test.md").write_text(
        "---\ntitle: 测试章节\nauthor: 李四\n---\n正文\n",
        encoding="utf-8")

    config = make_config(root=tmp_path)
    lib: Library = make_library(config)
    assets = tmp_path / "assets"
    (assets / "cache").mkdir(parents=True, exist_ok=True)
    (assets / "cache" / "x.png").write_bytes(PNG)
    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir(exist_ok=True)
    app_env(assets=assets, content=content, data=tmp_path / "data",
            tasks=tasks_dir, lib=lib, config=config)
    session = Session.current()
    session._resources.pop(PluginRegistryComponent, None)
    session._components.pop(PluginRegistryComponent, None)
    session.get[PluginRegistryComponent]()

    srv = _make_server()
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv, lib, tmp_path
    srv.shutdown()
    srv.server_close()


__all__ = [
    "DEFAULT_AUTH_GROUPS", "HU", "PNG", "WS", "_auth_body", "_cookie_token", "_gateway_get",
    "_gateway_json", "_gateway_post", "_gateway_post_json", "_get",
    "_json_any", "_json_dict", "_make_server", "_ndjson", "_patch_ask",
    "_patch_confirm", "_post", "_post_headers", "_uri_url",
]
