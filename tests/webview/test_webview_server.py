# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""WebView 服务器基础：helpers / 首页 / 404 / HEAD。"""
from __future__ import annotations

import json
import re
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

from tests.webview._webview_support import (  # noqa: F401
    PNG, _auth_body, _cfg_with_groups, _concurrent_posts, _cookie_token,
    _get, _head, _json_any, _json_dict, _ndjson, _patch_ask, _patch_confirm,
    _post, _post_headers, env,
)

pytestmark = pytest.mark.e2e




# --------------------------------------------------------------------------- #
# 辅助函数
# --------------------------------------------------------------------------- #

def _index_asset(srv, ext: str) -> str:
    """从首页提取指定扩展名的带哈希静态资源路径。"""
    code, body = _get(srv, "/")
    assert code == 200
    html = body.decode("utf-8")
    m = re.search(rf'(?:src|href)="(/static/assets/[^"]+\.{ext})"', html)
    assert m, f"index 未引用 .{ext} 资源"
    return m.group(1)


class TestHelpers:
    def test_json_safe_primitive(self):
        assert _json_safe(1) == 1
        assert _json_safe("a") == "a"
        assert _json_safe(None) is None

    def test_json_safe_dict(self):
        assert _json_safe({"a": 1}) == {"a": 1}

    def test_json_safe_path(self):
        # Path.__str__ 是平台相关的（Windows 用 \）；比较字符串化结果
        p = Path("a") / "b"
        assert _json_safe(p) == str(p)

    def test_collect_internal_uris_empty(self):
        assert _collect_internal_uris("") == []
        assert _collect_internal_uris("<p>no img</p>") == []

    def test_collect_internal_uris_one(self):
        html = ('<img src="/api/internal?uri='
                'get%3A%2F%2Fassets%2Ffoo">')
        assert _collect_internal_uris(html) == ["get://assets/foo"]

    def test_collect_internal_uris_multiple(self):
        html = ('<img src="/api/internal?uri=a%3A%2F%2Fb">'
                '<img src="/api/internal?uri=c%3A%2F%2Fd">')
        assert _collect_internal_uris(html) == ["a://b", "c://d"]


# --------------------------------------------------------------------------- #
# /
# --------------------------------------------------------------------------- #

class TestIndex:
    def test_index(self, env):
        srv, _, _ = env
        code, body = _get(srv, "/")
        assert code == 200
        assert len(body) > 0

    def test_static_refs_are_hashed_build_output(self, env):
        """首页引用 Vite 带内容哈希的构建产物，不再依赖 import map / ?v=。"""
        srv, _, _ = env
        code, body = _get(srv, "/")
        assert code == 200
        html = body.decode("utf-8")
        assert "__LECTORA_IMPORT_MAP__" not in html
        assert "?v=" not in html
        js = re.findall(r'src="(/static/assets/[^"]+\.js)"', html)
        css = re.findall(r'href="(/static/assets/[^"]+\.css)"', html)
        assert len(js) == 1 and len(css) == 1
        for ref in js + css:
            rel = ref[len("/static/"):]
            assert (_STATIC_DIR / rel).is_file()

    def test_hashed_assets_served_with_immutable_cache(self, env):
        """assets/ 下哈希资源长期不可变缓存，首页本身 no-cache。"""
        srv, _, _ = env
        code, body = _get(srv, "/")
        assert code == 200
        js_path = _index_asset(srv, "js")

        code, headers, body = _head(srv, js_path)
        assert code == 200
        assert body == b""
        assert int(headers["Content-Length"]) > 0
        assert headers["Content-Type"].startswith("application/javascript")
        assert "immutable" in headers["Cache-Control"]

        code, headers, body = _head(srv, "/")
        assert code == 200
        assert body == b""
        assert headers["Cache-Control"] == "no-cache"


# --------------------------------------------------------------------------- #
# 404
# --------------------------------------------------------------------------- #

class TestNotFound:
    def test_404(self, env):
        srv, _, _ = env
        code, _ = _get(srv, "/no/such/path")
        assert code == 404


# --------------------------------------------------------------------------- #
# HEAD（静态资源/首页回头部，其余 405）
# --------------------------------------------------------------------------- #

class TestHead:
    def test_static_head_headers_without_body(self, env):
        srv, _, _ = env
        code, headers, body = _head(srv, _index_asset(srv, "js"))
        assert code == 200
        assert int(headers["Content-Length"]) > 0
        assert headers["Content-Type"].startswith("application/javascript")
        assert body == b""

    def test_index_head(self, env):
        srv, _, _ = env
        code, headers, body = _head(srv, "/")
        assert code == 200
        assert headers["Content-Type"].startswith("text/html")
        assert int(headers["Content-Length"]) > 0
        assert body == b""

    def test_static_head_missing_is_404(self, env):
        srv, _, _ = env
        code, _, _ = _head(srv, "/static/nope.js")
        assert code == 404

    def test_api_head_is_405(self, env):
        srv, _, _ = env
        code, headers, body = _head(srv, "/api/tree")
        assert code == 405
        assert headers.get("Allow") == "GET"
        assert body == b""