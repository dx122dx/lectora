# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``lectora.utils.http`` 流式入口：open_stream / StreamResponse / transport_errors。

用本机慢速 HTTP server 验证：
- 分块读取按到达速率逐块返回（不是一次性缓冲）；
- ``timeout`` 是**每次读 / 低速**语义 —— 慢但持续的传输不会被掐断；
- 长时间无数据才失败（与 urllib 语义对齐）。
"""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lectora.utils.http import HttpHelper, StreamResponse, transport_errors

CHUNK = b"x" * 512


class _Slow(BaseHTTPRequestHandler):
    """``/n``：n 块、每块间隔 ``gap``；``/empty``：Content-Length=0。"""

    protocol_version = "HTTP/1.1"

    def do_GET(self):                                       # noqa: N802
        if self.path in ("/redir-ok", "/redir-loop", "/redir-meta"):
            loc = {
                "/redir-ok": "/1",                       # 回环内跳转：允许
                "/redir-loop": "/redir-loop",            # 自环：撞次数上限
                "/redir-meta": "http://169.254.169.254/latest/meta-data/",
            }[self.path]
            self.send_response(302)
            self.send_header("Location", loc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/empty":
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/burst":
            # 第 1 块立即发，第 2 块等 1s —— 用来证明是"边到边读"
            self.send_response(200)
            self.send_header("Content-Length", str(2 * len(CHUNK)))
            self.end_headers()
            self.wfile.write(CHUNK)
            self.wfile.flush()
            time.sleep(1.0)
            self.wfile.write(CHUNK)
            self.wfile.flush()
            return
        n = int(self.path.strip("/") or "1")
        self.send_response(200)
        self.send_header("Content-Length", str(n * len(CHUNK)))
        self.send_header("Content-Type", "application/octet-stream")
        self.end_headers()
        for _ in range(n):
            time.sleep(0.2)
            self.wfile.write(CHUNK)
            self.wfile.flush()

    def log_message(self, format, *args) -> None:          # noqa: A002, D102
        pass


@pytest.fixture(scope="module")
def slow_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


class TestUrllibFallback:
    """curl 被禁用后的 urllib 回退：``chunks`` 仍必须是**字节块迭代器**。

    回归守卫：回退分支曾把 ``_make`` 设为 ``resp.read1``（单次读取函数），
    ``for chunk in resp.chunks(n)`` 于是逐字节迭代出 int → 写盘报
    ``TypeError: a bytes-like object is required, not 'int'``。
    """

    @staticmethod
    def _urllib_only(monkeypatch) -> HttpHelper:
        http = HttpHelper()
        monkeypatch.setattr(http, "_curl_disabled", True)
        return http

    def test_chunks_yields_bytes(self, slow_server, monkeypatch):
        http = self._urllib_only(monkeypatch)
        with http.open_stream(f"{slow_server}/2", timeout=5) as resp:
            pieces = list(resp.chunks(64))
        assert pieces, "回退路径没有产出任何块"
        assert all(isinstance(p, (bytes, bytearray)) for p in pieces), \
            "chunks 产出了非字节块（被逐字节迭代成 int）"
        assert b"".join(pieces) == 2 * CHUNK

    def test_empty_body(self, slow_server, monkeypatch):
        http = self._urllib_only(monkeypatch)
        with http.open_stream(f"{slow_server}/empty", timeout=5) as resp:
            assert list(resp.chunks(64)) == []


class TestStreamResponse:
    def test_pieces_arrive_incrementally(self, slow_server):
        """第 1 块立即到达、第 2 块要等 1s → 不是"等全部到达再返回"。"""
        http = HttpHelper()
        with http.open_stream(f"{slow_server}/burst", timeout=5) as resp:
            assert resp.status == 200
            assert resp.header("content-length") == str(2 * len(CHUNK))
            it = resp.chunks(256)
            t0 = time.monotonic()
            first = next(it)
            t_first = time.monotonic() - t0
            rest = b"".join(it)
        assert first and len(first) + len(rest) == 2 * len(CHUNK)
        assert t_first < 0.8

    def test_chunks_only_once(self, slow_server):
        http = HttpHelper()
        with http.open_stream(f"{slow_server}/1", timeout=5) as resp:
            list(resp.chunks(64))
            with pytest.raises(RuntimeError, match="只能迭代一次"):
                resp.chunks(64)

    def test_slow_but_steady_not_killed(self, slow_server):
        """timeout=1 但每 0.2s 有数据 → 不被掐断（每次读/低速语义）。"""
        http = HttpHelper()
        with http.open_stream(f"{slow_server}/4", timeout=1) as resp:
            data = b"".join(resp.chunks(256))
        assert len(data) == 4 * len(CHUNK)

    def test_zero_length_body(self, slow_server):
        http = HttpHelper()
        with http.open_stream(f"{slow_server}/empty", timeout=5) as resp:
            assert list(resp.chunks(64)) == []


class TestTransportErrors:
    def test_includes_stdlib_and_curl(self):
        errs = transport_errors()
        import socket
        import urllib.error
        assert socket.timeout in errs
        assert urllib.error.URLError in errs
        assert OSError in errs
        # curl_cffi 已安装 → 应包含其 RequestException（两个后端统一重试口径）
        curl = pytest.importorskip("curl_cffi")
        assert issubclass(curl.requests.exceptions.RequestException, errs)


class TestOutboundUrlPolicy:
    """出站地址策略：禁自动重定向 + 逐跳校验。"""

    def test_allowed_hosts(self):
        from lectora.utils.http import _is_allowed_url
        assert _is_allowed_url("http://example.com/a.png")
        assert _is_allowed_url("https://example.com")
        assert _is_allowed_url("http://127.0.0.1:8000/x")      # 回环：本机源
        assert _is_allowed_url("http://192.168.1.10/x")        # RFC1918：LAN 源
        assert _is_allowed_url("http://[::1]:8000/x")

    def test_blocked_targets(self):
        from lectora.utils.http import _is_allowed_url
        assert not _is_allowed_url("file:///etc/passwd")       # 非 http(s)
        assert not _is_allowed_url("ftp://example.com/x")
        assert not _is_allowed_url("http://169.254.169.254/latest/meta-data/")
        assert not _is_allowed_url("http://0.0.0.0/x")
        assert not _is_allowed_url("http://224.0.0.1/x")
        assert not _is_allowed_url("http:///nohost")

    def test_redirect_within_allowed_host_is_followed(self, slow_server):
        """302 到同源（回环）→ 手动跟随，与旧行为一致。"""
        http = HttpHelper()
        assert http.get_bytes(f"{slow_server}/redir-ok", timeout=5) == CHUNK

    def test_redirect_to_metadata_is_rejected(self, slow_server):
        """302 → 169.254（链路本地）→ 拒绝，不再盲目跟随。"""
        http = HttpHelper()
        with pytest.raises(ValueError, match="拒绝访问该地址"):
            http.get_bytes(f"{slow_server}/redir-meta", timeout=5)

    def test_redirect_loop_is_bounded(self, slow_server):
        """自环重定向 → 撞次数上限报错，不无限跟随。"""
        http = HttpHelper()
        with pytest.raises(ValueError, match="重定向次数过多"):
            http.get_bytes(f"{slow_server}/redir-loop", timeout=5)

    def test_urllib_branch_same_policy(self, slow_server, monkeypatch):
        """urllib 兜底分支与 curl 同口径（禁自动跟随 + 逐跳校验）。"""
        http = HttpHelper()
        monkeypatch.setattr(http, "_get_session", lambda: None)
        assert http.get_bytes(f"{slow_server}/redir-ok", timeout=5) == CHUNK
        with pytest.raises(ValueError, match="拒绝访问该地址"):
            http.get_bytes(f"{slow_server}/redir-meta", timeout=5)


# --------------------------------------------------------------------------- #
# curl 后端与 Cloudflare 挑战
# --------------------------------------------------------------------------- #

class _FakeResp:
    """curl 响应的最小替身（只覆盖 ``get_bytes`` 用到的成员）。"""

    def __init__(self, status=200, body=b"ok", headers=None):
        self.status_code = status
        self.status = status
        self.headers = dict(headers or {})
        self.content = body
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def close(self):
        self.closed = True

    def iter_content(self):
        return iter([self.content])


class TestCurlBackendHeaders:
    """``User-Agent`` 归 curl 的 ``impersonate`` 所有（覆盖成别的版本 → 挑战）。"""

    @staticmethod
    def _capture(monkeypatch, resp):
        from lectora.utils import http as http_mod
        seen = {}

        def fake(session, method, url, *, impersonate, timeout, headers,
                 stream):
            seen.update(headers)
            return resp

        http = HttpHelper()
        monkeypatch.setattr(http, "_get_session", lambda: object())
        monkeypatch.setattr(http_mod, "_curl_fetch", fake)
        return http, seen

    def test_no_ua_injected(self, monkeypatch):
        http, seen = self._capture(monkeypatch, _FakeResp())
        url = "https://example.com/wiki/x"
        assert http.get_bytes(url, timeout=1) == b"ok"
        assert "User-Agent" not in seen
        assert seen == {}                    # 核心不含任何站点规则

    def test_explicit_headers_passed_through(self, monkeypatch):
        http, seen = self._capture(monkeypatch, _FakeResp())
        http.get_bytes("https://example.com/x", timeout=1,
                       headers={"Referer": "https://example.com/"})
        assert seen["Referer"] == "https://example.com/"

    def test_explicit_ua_passes_through(self, monkeypatch):
        http, seen = self._capture(monkeypatch, _FakeResp())
        http.get_bytes("https://example.com/x", timeout=1,
                       headers={"User-Agent": "custom/1.0"})
        assert seen["User-Agent"] == "custom/1.0"

    def test_plain_403_still_raises(self, monkeypatch):
        """没有 ``cf-mitigated`` 的 403 是**真失败**，不许被当成挑战吞掉。"""
        http, _ = self._capture(monkeypatch, _FakeResp(status=403))
        with pytest.raises(RuntimeError, match="HTTP 403"):
            http.get_bytes("https://example.com/x", timeout=1)


class _Challenge(BaseHTTPRequestHandler):
    """按 URL 决定挑战次数：``/page`` 一次、``/twice`` 两次、``/plain`` 恒 403。"""

    protocol_version = "HTTP/1.1"
    hits = 0
    challenged = 0

    def do_GET(self):                                       # noqa: N802
        cls = type(self)
        cls.hits += 1
        if self.path == "/plain":
            body = b"denied"
            self.send_response(403)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        needed = 2 if self.path == "/twice" else 1
        if cls.challenged < needed:
            cls.challenged += 1
            body = b"challenge"
            self.send_response(403)
            self.send_header("cf-mitigated", "challenge")
        else:
            body = b"ok"
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args) -> None:          # noqa: A002, D102
        pass


@pytest.fixture
def challenge_server():
    _Challenge.hits = 0
    _Challenge.challenged = 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Challenge)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


class TestCloudflareChallenge:
    """挑战不是「没权限」：换 urllib 重发，并按 host 记住。"""

    def test_falls_back_to_urllib(self, challenge_server):
        http = HttpHelper()
        assert http.get_bytes(f"{challenge_server}/page", timeout=5) == b"ok"
        assert _Challenge.challenged == 1
        assert http._urllib_only(f"{challenge_server}/page")

    def test_host_remembered_no_extra_curl(self, challenge_server):
        http = HttpHelper()
        assert http.get_bytes(f"{challenge_server}/page", timeout=5) == b"ok"
        hits = _Challenge.hits
        # 同一 host 第二次：直连 urllib，不再白打一次 curl
        assert http.get_bytes(f"{challenge_server}/page2", timeout=5) == b"ok"
        assert _Challenge.hits == hits + 1

    def test_stream_falls_back(self, challenge_server):
        http = HttpHelper()
        with http.open_stream(f"{challenge_server}/page", timeout=5) as resp:
            assert resp.status == 200
            assert b"".join(resp.chunks(64)) == b"ok"

    def test_urllib_also_challenged_recovers(self, challenge_server):
        """urllib 也吃到挑战时撤销记忆、重置 session 再打 curl，最终拿到 200。"""
        http = HttpHelper()
        assert http.get_bytes(f"{challenge_server}/twice", timeout=5) == b"ok"
        assert _Challenge.challenged == 2
        # 恢复后 host 记忆已撤销，仍可正常请求
        assert http.get_bytes(f"{challenge_server}/page", timeout=5) == b"ok"

    def test_stream_recovers_when_urllib_challenged(self, challenge_server):
        http = HttpHelper()
        with http.open_stream(f"{challenge_server}/twice", timeout=5) as resp:
            assert resp.status == 200
            assert b"".join(resp.chunks(64)) == b"ok"


class TestCurlCaBundle:
    """curl 与 urllib 共用系统信任根：合并系统证书库与 certifi。"""

    @staticmethod
    def _clean_env(monkeypatch):
        from lectora.utils import http as http_mod
        for name in http_mod._CA_ENV_VARS:
            monkeypatch.delenv(name, raising=False)

    def test_explicit_ca_env_defers_to_curl(self, monkeypatch, tmp_path):
        from lectora.utils import http as http_mod
        self._clean_env(monkeypatch)
        p = tmp_path / "custom.pem"
        p.write_text("custom", encoding="ascii")
        monkeypatch.setenv("CURL_CA_BUNDLE", str(p))
        assert http_mod._make_curl_ca_bundle() is None

    def test_ssl_cert_file_is_passed_to_curl(self, monkeypatch, tmp_path):
        from lectora.utils import http as http_mod
        self._clean_env(monkeypatch)
        p = tmp_path / "ssl.pem"
        p.write_text("custom", encoding="ascii")
        monkeypatch.setenv("SSL_CERT_FILE", str(p))
        assert http_mod._make_curl_ca_bundle() == str(p)

    def test_bundle_merges_certifi_and_os_store(self, monkeypatch, tmp_path):
        from lectora.utils import http as http_mod

        self._clean_env(monkeypatch)
        certifi_pem = tmp_path / "certifi.pem"
        certifi_pem.write_text("CERTIFI_MARKER", encoding="ascii")

        class _Ctx:
            def get_ca_certs(self, binary_form=False):
                assert binary_form
                return [b"os-der"]

        monkeypatch.setattr("certifi.where", lambda: str(certifi_pem))
        monkeypatch.setattr(http_mod.ssl, "create_default_context", lambda: _Ctx())
        monkeypatch.setattr(http_mod.ssl, "DER_cert_to_PEM_cert",
                            lambda _der: "OS_STORE_MARKER")
        monkeypatch.setattr(http_mod.tempfile, "gettempdir", lambda: str(tmp_path))

        path = http_mod._make_curl_ca_bundle()
        assert path and Path(path).is_file()
        text = Path(path).read_text(encoding="ascii")
        assert "CERTIFI_MARKER" in text
        assert "OS_STORE_MARKER" in text

    def test_failure_defers_to_curl(self, monkeypatch):
        from lectora.utils import http as http_mod
        self._clean_env(monkeypatch)
        monkeypatch.setattr(http_mod.ssl, "create_default_context",
                            lambda: (_ for _ in ()).throw(OSError("boom")))
        assert http_mod._make_curl_ca_bundle() is None

    def test_session_uses_bundle(self, monkeypatch):
        from lectora.utils import http as http_mod
        import curl_cffi.requests as creq

        seen = {}

        class _FakeSession:
            def __init__(self, **kw):
                seen.update(kw)

            def close(self):
                pass

        monkeypatch.setattr(http_mod, "_curl_ca_bundle", lambda: "bundle.pem")
        monkeypatch.setattr(creq, "Session", _FakeSession)
        http = HttpHelper()
        assert http._get_session() is not None
        assert seen["verify"] == "bundle.pem"
