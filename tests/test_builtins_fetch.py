# -*- coding: utf-8 -*-
"""``builtins.fetch``：tar 解包越界防护（评审 / 审计安全面）。"""
from __future__ import annotations

import io
import tarfile
from pathlib import Path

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
