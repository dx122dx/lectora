# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""webview 层的错误与安全回归。

- 远程 SVG 不得内联回显（nosniff + sandbox + 附件下载）
- HTTP 状态码按 ``resp.data["code"]`` 翻译，不匹配中文文案
- 鉴权探针是真实资源，不依赖「必然失败的调用」
- 脏整型参数 / 首页缺失 / handler 异常都不穿出，返回可读错误
"""
from __future__ import annotations

from pathlib import Path

import pytest

from lectora.utils.paths import is_valid_rel_path
from lectora.components.resource.types import (ERROR_CODE_INTERNAL,
                                ERROR_CODE_MALFORMED,
                                ERROR_CODE_UNAUTHENTICATED,
                                ERROR_CODE_UNAUTHORIZED,
                                ERROR_CODE_UNSUPPORTED)
from lectora.webview import auth
from lectora.webview import http_util as HU
from lectora.webview import server as S
from lectora.webview import static_assets as SA


class TestHttpStatusMapping:
    """语义码 → 状态码的唯一翻译表。"""

    @pytest.mark.parametrize("code,status", [
        (ERROR_CODE_UNAUTHORIZED, 401),
        (ERROR_CODE_UNAUTHENTICATED, 401),
        (ERROR_CODE_MALFORMED, 400),
        (ERROR_CODE_UNSUPPORTED, 400),
        (ERROR_CODE_INTERNAL, 500),
        ("busy", 500),
        ("not_found", 404),
        ("", 404),
    ])
    def test_mapping(self, code, status):
        assert HU._http_status(code) == status

    def test_default_overridable(self):
        assert HU._http_status("not_found", default=400) == 400

    def test_err_info_of_none_dict(self):
        class _R:
            data = "非 dict 兜底"

        assert HU._err_info(_R()) == ("", "")


class TestSvgHardening:
    """SVG 不得内联回显（nosniff + sandbox + 附件下载）。"""

    def test_is_svg_detects_name_and_ctype(self):
        assert HU._is_svg("a.svg", "image/svg+xml")
        assert HU._is_svg("a.SVG", "image/svg+xml")
        assert HU._is_svg("no-name", "image/svg+xml")
        assert not HU._is_svg("a.png", "image/png")
        assert not HU._is_svg("", "application/octet-stream")

    def test_put_body_emits_security_headers(self):
        sent: list[tuple[str, str]] = []

        class _H(S.ExportHandler):
            def __init__(self):  # 不调用 BaseHTTPRequestHandler.__init__
                pass

            def send_response(self, code, message=None):
                self.code = code

            def send_header(self, keyword, value):  # type: ignore[override]
                sent.append((keyword, value))

            def end_headers(self):
                pass

            @property
            def wfile(self):  # type: ignore[override]
                class _W:
                    def write(self, b):
                        sent.append(("__body__", str(len(b))))
                return _W()

        h = _H()
        h._put_body(200, b"x" * 5, "image/svg+xml", download_name="a.svg")
        heads = dict(sent)
        assert heads["X-Content-Type-Options"] == "nosniff"
        assert "sandbox" in heads["Content-Security-Policy"]
        assert "attachment" in heads["Content-Disposition"]
        assert heads["__body__"] == "5"

    def test_send_keeps_spa_runnable(self):
        """首页 / JSON 不沙箱化（否则 SPA 自己的脚本会被禁掉）。"""
        sent: list[tuple[str, str]] = []

        class _H(S.ExportHandler):
            def __init__(self):
                pass

            def send_response(self, code, message=None):
                pass

            def send_header(self, keyword, value):  # type: ignore[override]
                sent.append((keyword, value))

            def end_headers(self):
                pass

            @property
            def wfile(self):  # type: ignore[override]
                class _W:
                    def write(self, b):
                        pass
                return _W()

        _H()._send(200, b"<html>", "text/html; charset=utf-8")
        heads = dict(sent)
        assert heads["X-Content-Type-Options"] == "nosniff"
        assert "Content-Security-Policy" not in heads

    def test_serve_asset_attaches_svg(self, tmp_path, monkeypatch):
        """SVG asset 经 HTTP 路径必须带 Content-Disposition。"""
        from lectora.components.resource.asset import Asset
        p = tmp_path / "x.svg"
        p.write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
        asset = Asset(uri="get://assets/cache/x.svg", _path=p)
        sent: list[tuple[str, str]] = []

        class _H(S.ExportHandler):
            def __init__(self):
                pass

            def send_response(self, code, message=None):
                pass

            def send_header(self, keyword, value):  # type: ignore[override]
                sent.append((keyword, value))

            def end_headers(self):
                pass

            @property
            def wfile(self):  # type: ignore[override]
                class _W:
                    def write(self, b):
                        pass
                return _W()

        _H()._serve_asset(asset)
        heads = dict(sent)
        assert heads["Content-Type"] == "image/svg+xml"
        assert "attachment" in heads["Content-Disposition"]
        assert heads["X-Content-Type-Options"] == "nosniff"


class TestAuthProbe:
    """探针必须是真实、只读、**每次签发都必然包含**的权限能过的资源。"""

    def test_probe_is_real_resource(self):
        from lectora.components.resource.origins import ORIGIN_RESOLVERS
        from lectora.components.resource.uri import Parser
        parsed = Parser.parse(auth._AUTH_PROBE)
        assert parsed.runner == "get"
        assert parsed.origin_type == "security"
        assert parsed.origin_type in ORIGIN_RESOLVERS
        # 探针 path 不能为空（空 path 让 resolve 直接失败）
        assert parsed.path.strip("/") != ""

    def test_probe_covered_by_required_group(self):
        """required 组的权限必须覆盖探针。

        探针必须落在 required 组：``config`` 是可取消的 default 组，用户不勾选
        时 ``authed`` 恒为 False，前端会反复弹授权面板。
        """
        from lectora.components.config import DEFAULT_AUTH_GROUPS
        from lectora.components.security import SecurityManager
        req = SecurityManager._norm_request(auth._AUTH_PROBE)
        required = [p for spec in DEFAULT_AUTH_GROUPS.values()
                    if spec.get("type") == "required"
                    for p in spec.get("permission") or []]
        assert required, "内置组里必须有 required 组"
        assert any(SecurityManager._matches(req, p) for p in required)


class TestSafePathCharset:
    """rel 路径口径已收敛到 ``lectora.utils.paths.is_valid_rel_path``（唯一实现）：
    只禁危险字符，正常中文标点不能被判"路径不合法"。"""

    @pytest.mark.parametrize("rel", [
        "第12章 决战（上）", "A&B", "《外传》", "卷·一", "50%", "a+b",
        "a b", "【外传】",
    ])
    def test_punctuation_accepted(self, rel):
        assert is_valid_rel_path(rel) is True

    @pytest.mark.parametrize("rel", [
        "a\\b", "a:b", 'a"b', "a<b", "a>b", "a|b", "a\x00b", "a\tb",
    ])
    def test_dangerous_rejected(self, rel):
        assert is_valid_rel_path(rel) is False


class TestQueryInt:
    """脏参数不得抛穿 handler。"""

    @pytest.mark.parametrize("raw,expect", [
        (["12"], 12),      # 正常
        ([""], 7),         # 空值 → default
        (["abc"], 7),      # 脏值 → default
        (None, 7),         # key 缺失 → default
        (["-5"], 0),       # 越下界 → 夹到 lo
        (["999999"], 250),  # 越上界 → 夹到 hi
    ])
    def test_qint(self, raw, expect):
        qs = {"n": raw} if raw is not None else {}
        assert HU._qint(qs, "n", 7, hi=250) == expect

    def test_qint_clamps_high(self):
        assert HU._qint({"n": ["99999"]}, "n", 10, hi=100) == 100

    def test_qint_missing_key(self):
        assert HU._qint({}, "n", 5) == 5


class TestIndexPageFallback:
    def test_missing_index_returns_html_message(self, monkeypatch,
                                                tmp_path):
        monkeypatch.setattr(SA, "_STATIC_DIR", tmp_path / "nope")
        monkeypatch.setattr(SA, "_INDEX_CACHE", {"mtime": None, "text": ""})
        page = SA._index_page()
        assert "静态资源" in page and page.startswith("<!DOCTYPE html>")

    def test_undecodable_index_returns_html_message(self, monkeypatch,
                                                    tmp_path):
        monkeypatch.setattr(SA, "_STATIC_DIR", tmp_path)
        (tmp_path / "index.html").write_bytes(b"\xff\xfe\x00bad")
        monkeypatch.setattr(SA, "_INDEX_CACHE", {"mtime": None, "text": ""})
        page = SA._index_page()
        assert "读取失败" in page


class TestHandlerFallback:
    def test_do_get_exception_returns_500(self, monkeypatch):
        replies: list[tuple[dict, int]] = []

        class _H(S.ExportHandler):
            def __init__(self):
                self.path = "/api/boom"

            def _err(self, msg, code=400):
                replies.append(({"error": msg}, code))

        def _boom(_h):
            raise RuntimeError("boom")

        monkeypatch.setattr(S, "dispatch_get", _boom)
        _H().do_GET()
        assert replies and replies[0][1] == 500

    def test_do_post_exception_returns_500(self, monkeypatch):
        replies: list[tuple[dict, int]] = []

        class _H(S.ExportHandler):
            def __init__(self):
                self.path = "/api/tasks"

            def _err(self, msg, code=400):
                replies.append(({"error": msg}, code))

        def _boom(_h):
            raise RuntimeError("boom")

        monkeypatch.setattr(S, "dispatch_post", _boom)
        _H().do_POST()
        assert replies and replies[0][1] == 500

    @pytest.mark.parametrize("exc", [
        BrokenPipeError, ConnectionResetError, ConnectionAbortedError,
    ])
    def test_client_disconnect_is_quiet(self, exc, monkeypatch):
        """客户端中途断开：不再穿出（旧行为会打 ERROR 堆栈），也不再发 500。

        典型触发：刷新页面 / 关标签 / 取消图片加载时的
        ``[WinError 10053] 你的主机中的软件中止了一个已建立的连接``。
        """
        replies: list[tuple[dict, int]] = []

        class _H(S.ExportHandler):
            def __init__(self):
                self.path = "/"

            def _err(self, msg, code=400):
                replies.append(({"error": msg}, code))

        def _boom(_h):
            raise exc("client gone")

        monkeypatch.setattr(S, "dispatch_get", _boom)
        _H().do_GET()          # 不得抛出
        assert replies == []   # 也不得再写响应（socket 已废）

    def test_fail_response_never_raises(self):
        class _H(S.ExportHandler):
            def __init__(self):
                pass

            def _err(self, msg, code=400):
                raise OSError("socket already closed")

        _H()._fail_response()   # 不得抛出


def test_static_dir_exists():
    """静态目录本体仍在（回归 guards 不被误改）。"""
    assert Path(SA._STATIC_DIR).name == "static"
