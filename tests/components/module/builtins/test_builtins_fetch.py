# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``builtins.fetch``：tar 解包越界防护 + api 策略并发下载。"""
from __future__ import annotations

import io
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lectora.components.module.builtins import fetch as F
from lectora.components.module.builtins.fetch import _extract


class _FakeLog:
    """``ctx.log`` 的替身：各测试 ctx 把 ``msgs`` 攒起来断言文案。"""

    def __init__(self, ctx) -> None:
        self._ctx = ctx

    def debug(self, msg: str) -> None:
        self._ctx.msgs.append(msg)

    def info(self, msg: str) -> None:
        self._ctx.msgs.append(msg)

    def warning(self, msg: str) -> None:
        self._ctx.msgs.append(msg)

    def error(self, msg: str) -> None:
        self._ctx.msgs.append(msg)


class _Ctx:
    def __init__(self) -> None:
        self.msgs: list[str] = []
        self.log = _FakeLog(self)


def _add(tf: tarfile.TarFile, name: str, data: bytes = b"",
         *, is_dir: bool = False) -> None:
    info = tarfile.TarInfo(name=name)
    if is_dir:
        info.type = tarfile.DIRTYPE
        info.size = 0
        tf.addfile(info)
        return
    info.size = len(data)
    tf.addfile(info, io.BytesIO(data))


def _make_tarball(path: Path, members: list[tuple[str, bytes, bool]]) -> Path:
    with tarfile.open(path, "w:gz") as tf:
        for name, data, is_dir in members:
            _add(tf, name, data, is_dir=is_dir)
    return path


def test_extract_normal_tree(tmp_path: Path):
    tarball = _make_tarball(tmp_path / "ok.tar.gz", [
        ("repo", b"", True),
        ("repo/content", b"", True),
        ("repo/content/a.md", "正文".encode("utf-8"), False),
    ])
    target = tmp_path / "out"
    # _extract 只用到 ctx 的 log 面，替身够用
    assert _extract(tarball, target, "content", _Ctx()) == 1  # type: ignore[arg-type]
    assert (target / "a.md").is_file()


def test_extract_rejects_traversal_member(tmp_path: Path):
    tarball = _make_tarball(tmp_path / "evil.tar.gz", [
        ("repo", b"", True),
        ("repo/content", b"", True),
        ("repo/content/ok.md", b"ok", False),
        ("repo/content/../../../evil.md", b"evil", False),
        ("repo/content/..\\..\\evil2.md", b"evil", False),
    ])
    target = tmp_path / "out"
    n = _extract(tarball, target, "content", _Ctx())  # type: ignore[arg-type]
    assert n == 1
    assert (target / "ok.md").is_file()
    assert not (tmp_path / "evil.md").exists()
    assert not (tmp_path.parent / "evil.md").exists()
    assert not (target / ".." / "evil2.md").exists()


# --------------------------------------------------------------------------- #
# _fetch_api（strategy=api：tree API 列文件 → 并发 raw 下载）
# --------------------------------------------------------------------------- #

class _ApiCtx:
    """``_fetch_api`` 需要的 ctx 面（progress / log / http.get_bytes）。"""

    class _Http:
        def __init__(self, payloads: dict[str, bytes]) -> None:
            self.payloads = payloads
            self.calls: list[str] = []

        def get_bytes(self, url: str, timeout: float = 30) -> bytes:
            self.calls.append(url)
            name = url.rsplit("/", 1)[-1]
            if name not in self.payloads:
                raise OSError(f"404 {url}")
            return self.payloads[name]

    def __init__(self, payloads: dict[str, bytes]) -> None:
        self.http = self._Http(payloads)
        self.msgs: list[str] = []
        self.progresses: list = []
        self.log = _FakeLog(self)

    def progress(self, p) -> None:
        self.progresses.append(p)


def _tree(*paths: str) -> list[dict]:
    return [{"type": "blob", "path": p} for p in paths]


def _patch_tree(monkeypatch, tree: list[dict]) -> None:
    monkeypatch.setattr(F, "_fetch_tree", lambda repo, branch, ctx: tree)


def test_fetch_api_downloads_matching_blobs(monkeypatch, tmp_path: Path):
    # tree API 的 path 是**仓库根相对**路径（含 content/ 前缀）
    _patch_tree(monkeypatch, _tree("content/a.md",
                                   "content/sub/b.md",
                                   "other/c.md"))        # 不在 content/ 下
    ctx = _ApiCtx({"a.md": b"A", "b.md": b"B"})
    target = tmp_path / "out"
    n = F._fetch_api("content", target, 2,
                     ctx,  # type: ignore[arg-type]
                     repo="x/y", branch="main")
    assert n == 2
    assert (target / "a.md").read_bytes() == b"A"
    assert (target / "sub" / "b.md").read_bytes() == b"B"
    assert not (target / "other").exists()
    assert len(ctx.http.calls) == 2


def test_fetch_api_partial_failure_ignored(monkeypatch, tmp_path: Path):
    _patch_tree(monkeypatch, _tree("content/a.md", "content/bad.md"))
    ctx = _ApiCtx({"a.md": b"A"})
    n = F._fetch_api("content", tmp_path / "out", 2,
                     ctx,  # type: ignore[arg-type]
                     repo="x/y", branch="main")
    assert n == 1
    assert any("失败" in m for m in ctx.msgs)


def test_fetch_api_all_failed_raises(monkeypatch, tmp_path: Path):
    _patch_tree(monkeypatch, _tree("content/a.md"))
    with pytest.raises(RuntimeError, match="全部失败"):
        F._fetch_api("content", tmp_path / "out", 1,
                     _ApiCtx({}),  # type: ignore[arg-type]
                     repo="x/y", branch="main")


def test_fetch_api_no_match_raises(monkeypatch, tmp_path: Path):
    _patch_tree(monkeypatch, _tree("other/c.md"))
    with pytest.raises(RuntimeError, match="未找到"):
        F._fetch_api("content", tmp_path / "out", 1,
                     _ApiCtx({}),  # type: ignore[arg-type]
                     repo="x/y", branch="main")


# --------------------------------------------------------------------------- #
# 流式下载：_download_once / _download_single（经 utils.http.open_stream）
# --------------------------------------------------------------------------- #

BODY = b"hello-stream" * 100


class _HttpCtx:
    """``_download_*`` 需要的 ctx 面。"""

    def __init__(self, retry=None) -> None:
        from lectora.utils.http import HttpHelper
        from lectora.components.module.policy import RetryPolicy
        self.http = HttpHelper()
        self.retry = retry or RetryPolicy(max_times=1, delay=0.0)
        self.msgs: list[str] = []
        self.frames: list = []
        self.log = _FakeLog(self)

    def progress(self, p) -> None:
        self.frames.append(p)


class _Files(BaseHTTPRequestHandler):
    """``/file`` 正常；``/flaky`` 前两次 500、之后 200。"""

    protocol_version = "HTTP/1.1"
    hits = 0

    def do_GET(self):                                       # noqa: N802
        if self.path == "/flaky":
            type(self).hits += 1
            if type(self).hits <= 2:
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        self.send_response(200)
        self.send_header("Content-Length", str(len(BODY)))
        self.end_headers()
        self.wfile.write(BODY)

    def log_message(self, format, *args) -> None:          # noqa: A002, D102
        pass


@pytest.fixture
def file_server():
    _Files.hits = 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Files)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_download_once_streams_to_disk(file_server, tmp_path: Path):
    dest = tmp_path / "out.bin"
    ctx = _HttpCtx()
    F._download_once(f"{file_server}/file", dest, ctx)  # type: ignore[arg-type]
    assert dest.read_bytes() == BODY
    assert ctx.frames[-1].bytes_done == len(BODY)
    assert ctx.frames[-1].bytes_total == len(BODY)


def test_download_single_retries_http_error(file_server, tmp_path: Path):
    """500 也属"传输失败"：curl 侧的异常同样走 retry_on（transport_errors）。"""
    from lectora.components.module.policy import RetryPolicy
    dest = tmp_path / "out.bin"
    ctx = _HttpCtx(retry=RetryPolicy(max_times=3, delay=0.0))
    F._download_single(f"{file_server}/flaky", dest, ctx)  # type: ignore[arg-type]
    assert dest.read_bytes() == BODY
    assert any("重试" in m for m in ctx.msgs)
