# -*- coding: utf-8 -*-
"""``builtins.fetch``：tar 解包越界防护 + api 策略并发下载。"""
from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from src.builtins import fetch as F
from src.builtins.fetch import _extract


class _Ctx:
    def __init__(self) -> None:
        self.msgs: list[str] = []

    def log(self, msg: str) -> None:
        self.msgs.append(msg)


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
    assert _extract(tarball, target, "content", _Ctx()) == 1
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
    n = _extract(tarball, target, "content", _Ctx())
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

    def log(self, msg: str) -> None:
        self.msgs.append(msg)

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
    n = F._fetch_api({"repo": "x/y", "branch": "main"}, "content", target,
                     2, ctx)
    assert n == 2
    assert (target / "a.md").read_bytes() == b"A"
    assert (target / "sub" / "b.md").read_bytes() == b"B"
    assert not (target / "other").exists()
    assert len(ctx.http.calls) == 2


def test_fetch_api_partial_failure_ignored(monkeypatch, tmp_path: Path):
    _patch_tree(monkeypatch, _tree("content/a.md", "content/bad.md"))
    ctx = _ApiCtx({"a.md": b"A"})
    n = F._fetch_api({"repo": "x/y", "branch": "main"}, "content",
                     tmp_path / "out", 2, ctx)
    assert n == 1
    assert any("失败" in m for m in ctx.msgs)


def test_fetch_api_all_failed_raises(monkeypatch, tmp_path: Path):
    _patch_tree(monkeypatch, _tree("content/a.md"))
    with pytest.raises(RuntimeError, match="全部失败"):
        F._fetch_api({"repo": "x/y", "branch": "main"}, "content",
                     tmp_path / "out", 1, _ApiCtx({}))


def test_fetch_api_no_match_raises(monkeypatch, tmp_path: Path):
    _patch_tree(monkeypatch, _tree("other/c.md"))
    with pytest.raises(RuntimeError, match="未找到"):
        F._fetch_api({"repo": "x/y", "branch": "main"}, "content",
                     tmp_path / "out", 1, _ApiCtx({}))
