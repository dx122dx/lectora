# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置 webview 宿主插件：浏览器授权、权限组与 cookie 生命周期。"""
from __future__ import annotations

import json

from tests.webview._webview_support import (  # noqa: F401
    _auth_body, _cookie_token, _gateway_get, _get, _json_any, _json_dict,
    _patch_ask, _patch_confirm, _post, _post_headers, env)


def _authorize(srv, monkeypatch, groups=None, *, code="123456"):
    _patch_ask(monkeypatch, answer=True)
    status, headers = _post_headers(
        srv, "/api/auth/request",
        body=_auth_body(groups, code=code))
    return status, headers, _cookie_token(headers.get("Set-Cookie", ""))


def test_permissions_menu_lists_groups(env):
    srv, _lib, _tmp = env
    code, data = _json_dict(srv, "/api/auth/permissions")
    assert code == 200
    ids = {g["id"] for g in data["groups"]}
    assert {"manage", "content", "assets", "config"} <= ids
    assert data["asking_code"]["length"] == 6


def test_check_and_info_without_cookie(env):
    srv, _lib, _tmp = env
    code, data = _json_dict(srv, "/api/auth/check")
    assert (code, data["authed"]) == (200, False)
    code, data = _json_dict(srv, "/api/auth/info")
    assert (code, data["authorized"]) == (200, False)


def test_check_requires_self_manage_permission(env, make_token):
    srv, _lib, _tmp = env
    only_content = make_token(["get://content/**"], name="reader")
    code, data = _json_dict(srv, "/api/auth/check", token=only_content)
    assert (code, data["authed"]) == (200, False)
    manage = make_token(["get://security/tokens/*/@self"], name="mgr")
    code, data = _json_dict(srv, "/api/auth/check", token=manage)
    assert (code, data["authed"]) == (200, True)


def test_request_grants_required_plus_selected_groups(env, monkeypatch):
    srv, _lib, _tmp = env
    code, headers, token = _authorize(srv, monkeypatch, ["content"])
    assert code == 200
    assert token
    assert "HttpOnly" in headers.get("Set-Cookie", "")
    assert "SameSite=Lax" in headers.get("Set-Cookie", "")
    code, info = _json_dict(srv, "/api/auth/info", token=token)
    assert code == 200 and info["authorized"] is True
    perms = set(info["permissions"])
    assert "get://security/tokens/*/@self" in perms
    assert "get://content/**" in perms
    assert "get://assets/**" not in perms
    assert _gateway_get(srv, "get://content/test", token=token)[0] == 200
    assert _gateway_get(srv, "get://assets/cache/x.png", token=token)[0] == 401
    code, check = _json_dict(srv, "/api/auth/check", token=token)
    assert (code, check["authed"]) == (200, True)


def test_request_rejected_when_user_denies(env, monkeypatch):
    srv, _lib, _tmp = env
    _patch_ask(monkeypatch, answer=False)
    code, _body = _post(srv, "/api/auth/request",
                        body=_auth_body(["content"]))
    assert code == 403


def test_request_wrong_code_rejected(env, monkeypatch):
    srv, _lib, _tmp = env
    calls = _patch_ask(monkeypatch, answer=True)
    code, _body = _post(srv, "/api/auth/request",
                        body=_auth_body(["content"], code="12"))
    assert code == 400
    assert calls["n"] == 0


def test_request_unknown_groups_ignored_but_required_granted(env, monkeypatch):
    srv, _lib, _tmp = env
    code, _headers, token = _authorize(srv, monkeypatch, ["no-such-group"])
    assert code == 200
    _code, info = _json_dict(srv, "/api/auth/info", token=token)
    assert set(info["permissions"]) == {"get://security/tokens/*/@self"}


def test_covers_self_reports_partial_token(env, monkeypatch):
    srv, _lib, _tmp = env
    _code, _headers, token = _authorize(srv, monkeypatch, ["content"])
    code, body = _get(
        srv, "/api/auth/covers?permissions="
             "get%3A%2F%2Fcontent%2F**%2Cget%3A%2F%2Fassets%2F**",
        token=token)
    assert code == 200
    assert json.loads(body.decode("utf-8"))["covered"] is False
    code, body = _get(
        srv, "/api/auth/covers?permissions=get%3A%2F%2Fcontent%2F**",
        token=token)
    assert code == 200
    assert json.loads(body.decode("utf-8"))["covered"] is True


def test_renew_and_revoke_cookie_token(env, monkeypatch):
    srv, _lib, _tmp = env
    _code, _headers, token = _authorize(srv, monkeypatch, ["content"])
    _c, before = _json_dict(srv, "/api/auth/info", token=token)
    assert before["renew"]["allowed"] is True

    code, body = _post(srv, "/api/auth/renew", token=token)
    assert code == 200
    assert json.loads(body.decode("utf-8"))["ok"] is True
    _c, after = _json_dict(srv, "/api/auth/info", token=token)
    assert after["expires_at"] >= before["expires_at"]

    code, headers = _post_headers(srv, "/api/auth/revoke", token=token)
    assert code == 200
    assert "Max-Age=0" in headers.get("Set-Cookie", "")
    _c, gone = _json_dict(srv, "/api/auth/info", token=token)
    assert gone["authorized"] is False


def test_asking_code_zero_uses_confirm(env, monkeypatch):
    from tests.webview._webview_support import _make_server

    srv = _make_server({"auth": {"asking_code": {"length": 0}}})
    import threading

    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        calls = _patch_confirm(monkeypatch, answer=True)
        code, body = _post(srv, "/api/auth/request",
                           body=_auth_body(["content"], code=""))
        assert code == 200
        assert calls["n"] == 1
        assert json.loads(body.decode("utf-8"))["ok"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_custom_auth_groups_from_plugin_settings(env):
    from tests.webview._webview_support import _make_server

    srv = _make_server({"auth": {"groups": {
        "read": {"label": "只读内容",
                 "permission": ["get://content/**"],
                 "type": "required"},
    }}})
    import threading

    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        code, data = _json_dict(srv, "/api/auth/permissions")
        assert code == 200
        ids = [g["id"] for g in data["groups"]]
        assert ids[0] == "read"
        # 自定义组未覆盖页面声明的权限时，页面所需权限自动并入可选组
        assert any(i.startswith("ui.page.") for i in ids)
    finally:
        srv.shutdown()
        srv.server_close()
