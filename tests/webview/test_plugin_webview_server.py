# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置 webview 宿主插件：页面挂载、UI 元数据与通用 URI 网关。"""
from __future__ import annotations

import json
import re

from tests.webview._webview_support import (  # noqa: F401
    PNG, WS, _gateway_get, _gateway_json, _gateway_post, _get, _json_dict,
    _ndjson, _post, _uri_url, env)


def _full_token(make_token):
    return make_token(["*://**"], name="ui-admin")


def test_reader_page_requires_declared_permissions(env, make_token):
    srv, _lib, _tmp = env
    code, _ = _get(srv, "/app/lectora.webview.reader/reader/")
    assert code == 403
    limited = make_token(["get://assets/**"], name="reader-limited")
    code, _ = _get(srv, "/app/lectora.webview.reader/reader/",
                   token=limited)
    assert code == 403
    code, _ = _get(srv, "/app/lectora.webview.reader/reader/",
                   token=_full_token(make_token))
    assert code == 200


def test_root_redirects_to_shell_page(env):
    srv, _lib, _tmp = env
    import http.client

    host, port = srv.server_address[:2]
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", "/")
        resp = conn.getresponse()
        assert resp.status == 302
        assert resp.getheader("Location") == "/app/lectora.webview/shell/"
    finally:
        conn.close()


def test_shell_page_and_assets_are_served(env):
    srv, _lib, _tmp = env
    code, html = _get(srv, "/app/lectora.webview/shell/")
    assert code == 200
    text = html.decode("utf-8")
    m = re.search(r'src="\./(assets/[^"]+\.js)"', text)
    assert m is not None
    code, body = _get(srv, "/app/lectora.webview/shell/" + m.group(1))
    assert code == 200
    assert len(body) > 1000


def test_missing_asset_404_and_spa_fallback_to_entry(env):
    srv, _lib, _tmp = env
    code, _ = _get(srv, "/app/lectora.webview/shell/assets/missing.js")
    assert code == 404
    code, html = _get(srv, "/app/lectora.webview/shell/some/route")
    assert code == 200
    assert b"<div id=\"root\">" in html


def test_page_asset_traversal_rejected(env):
    srv, _lib, _tmp = env
    import http.client

    host, port = srv.server_address[:2]
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", "/app/lectora.webview/shell/%2e%2e/plugin.json")
        resp = conn.getresponse()
        assert resp.status == 403
    finally:
        conn.close()


def test_ui_metadata_lists_pages_and_panels(env, make_token):
    srv, _lib, _tmp = env
    tok = _full_token(make_token)
    code, data = _json_dict(srv, "/api/ui", token=tok)
    assert code == 200
    page_ids = [p["id"] for p in data["pages"]]
    assert "lectora.webview:shell" in page_ids
    assert "lectora.webview.reader:reader" in page_ids
    assert "lectora.webview.tasks:tasks" in page_ids
    reader = next(p for p in data["pages"]
                  if p["id"] == "lectora.webview.reader:reader")
    assert reader["url"] == "/app/lectora.webview.reader/reader/"
    assert reader["nav"] is True
    panel_ids = [p["id"] for p in data["panels"]]
    assert "lectora.webview.reader:reader-info" in panel_ids
    assert any(b["type"] == "text" for p in data["panels"]
               for b in p["blocks"])


def test_ui_metadata_filters_by_token_coverage(env, make_token):
    srv, _lib, _tmp = env
    code, data = _json_dict(srv, "/api/ui")
    assert code == 200
    assert data["pages"] == [] and data["panels"] == []
    partial = make_token(["get://security/tokens/*/@self",
                          "get://content/**"], name="partial")
    code, data = _json_dict(srv, "/api/ui", token=partial)
    assert code == 200
    assert [p["id"] for p in data["pages"]] == ["lectora.webview:shell"]
    assert "lectora.webview.reader:reader-info" in [
        p["id"] for p in data["panels"]]


def test_gateway_requires_auth(env):
    srv, _lib, _tmp = env
    code, _ = _gateway_get(srv, "get://content/test")
    assert code == 401
    code, _ = _gateway_get(srv, "get://content/test",
                           token="not-a-token")
    assert code == 401
    code, _ = _gateway_get(srv, "get://content/test", token="garbage")
    assert code == 401
    code, _ = _get(srv, _uri_url("get://task/types"), gateway_header=False)
    assert code == 403


def test_gateway_public_read_allows_image_without_custom_header(
        env, make_token):
    srv, _lib, _tmp = env
    tok = make_token(["get://assets/**"], name="reader")
    code, body = _get(srv, _uri_url("get://assets/cache/x.png"),
                      token=tok, gateway_header=False)
    assert code == 200
    assert body == PNG


def test_gateway_content_json(env, make_token):
    srv, _lib, _tmp = env
    tok = make_token(["get://content/**"], name="reader")
    code, data = _gateway_json(srv, "get://content/test", token=tok)
    assert code == 200
    assert data["kind"] == "content"
    assert data["data"]["title"] == "测试章节"


def test_gateway_not_found_and_malformed(env, make_token):
    srv, _lib, _tmp = env
    tok = make_token(["get://content/**"], name="reader")
    code, _data = _gateway_json(srv, "get://content/nosuch", token=tok)
    assert code == 404
    code, _ = _get(srv, "/api/uri")
    assert code == 400
    code, _ = _post(srv, "/api/uri", body=b'{"uri":"get://content/test","params":[]}')
    assert code == 400


def test_gateway_children_stream(env, make_token):
    srv, _lib, _tmp = env
    tok = make_token(["library://content/**"], name="reader")
    uri = "library://content/"
    code, lines = _ndjson(srv, _uri_url(uri, {"query": "children", "iter": "1"}),
                          token=tok)
    assert code == 200
    assert lines[0]["total"] == 1
    assert lines[-1] == {"done": True}
    items = lines[1:-1]
    assert [i["name"] for i in items] == ["test"]


def test_gateway_open_file_bytes(env, make_token):
    srv, _lib, _tmp = env
    tok = make_token(["get://assets/**"], name="reader")
    code, body = _gateway_get(srv, "get://assets/cache/x.png", token=tok)
    assert code == 200
    assert body == PNG


def test_gateway_post_passes_structured_params(env, make_token):
    srv, _lib, _tmp = env
    tok = make_token(["get://task/types**"], name="tasks")
    code, body = _gateway_post(srv, "get://task/types", {}, token=tok)
    assert code == 200
    data = json.loads(body.decode("utf-8"))
    assert data["kind"] == "value"
    assert isinstance(data["data"], list)


def test_gateway_get_rejects_mutating_uri(env, make_token):
    srv, _lib, _tmp = env
    tok = _full_token(make_token)
    code, _ = _gateway_get(srv, "get://task/delete/export/k1", token=tok)
    assert code == 405
    code, _ = _gateway_get(srv, "get://security/tokens/revoke/x", token=tok)
    assert code == 405
    code, _ = _gateway_get(srv, "open://assets/x?mode=w", token=tok)
    assert code == 405


def test_gateway_copy_to_param_is_server_controlled(tmp_path):
    out = tmp_path / "out"
    params = {"params": {"x": 1}, "copy_to": "/evil"}
    clean = WS.sanitize_gateway_params("get://task/create/export", params, out)
    assert clean == {"params": {"x": 1}, "copy_to": str(out)}
    clean = WS.sanitize_gateway_params(
        "get://task/create/export", params, None)
    assert clean == {"params": {"x": 1}}
    other = WS.sanitize_gateway_params(
        "get://content/a", {"copy_to": "/evil", "token": "forged"}, out)
    assert other == {}
