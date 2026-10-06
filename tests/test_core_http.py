# -*- coding: utf-8 -*-
"""``core.http`` 流式入口：open_stream / StreamResponse / transport_errors。

用本机慢速 HTTP server 验证：
- 分块读取按到达速率逐块返回（不是一次性缓冲）；
- ``timeout`` 是**每次读 / 低速**语义 —— 慢但持续的传输不会被掐断；
- 长时间无数据才失败（与 urllib 语义对齐）。
"""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from src.core.http import HttpHelper, StreamResponse, transport_errors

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
        from src.core.http import _is_allowed_url
        assert _is_allowed_url("http://example.com/a.png")
        assert _is_allowed_url("https://example.com")
        assert _is_allowed_url("http://127.0.0.1:8000/x")      # 回环：本机源
        assert _is_allowed_url("http://192.168.1.10/x")        # RFC1918：LAN 源
        assert _is_allowed_url("http://[::1]:8000/x")

    def test_blocked_targets(self):
        from src.core.http import _is_allowed_url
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
