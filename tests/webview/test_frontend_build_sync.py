# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""前端构建产物同步校验：源码在 frontend/，产物在内置插件 static/。"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tests._paths import ROOT

_FRONTEND = ROOT / "frontend"
_BUILTIN = ROOT / "src" / "lectora" / "builtin_plugins"
_VITE_BIN = _FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
_TEXT_SUFFIXES = {".html", ".css", ".js", ".json", ".map", ".svg", ".txt"}

_APPS = (
    ("vite.config.shell.ts", _BUILTIN / "lectora.webview" / "static"),
    ("vite.config.reader.ts", _BUILTIN / "lectora.webview.reader" / "static"),
    ("vite.config.tasks.ts", _BUILTIN / "lectora.webview.tasks" / "static"),
)


def _files_under(root: Path) -> dict[str, Path]:
    if not root.is_dir():
        return {}
    return {
        p.relative_to(root).as_posix(): p
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _comparable_bytes(path: Path) -> bytes:
    raw = path.read_bytes()
    if path.suffix in _TEXT_SUFFIXES:
        return raw.replace(b"\r\n", b"\n")
    return raw


@pytest.mark.parametrize(("config", "static_dir"), _APPS,
                         ids=[Path(c).stem.removeprefix("vite.config.")
                              for c, _ in _APPS])
def test_frontend_build_artifacts_are_in_sync(tmp_path, config, static_dir):
    node = shutil.which("node")
    if node is None:
        pytest.skip("本机无 node，无法校验前端构建产物同步")
    if not _VITE_BIN.is_file():
        pytest.skip("frontend 依赖未安装，无法校验构建产物同步")

    out_dir = tmp_path / "static"
    proc = subprocess.run(
        [node, str(_VITE_BIN), "build", "--config", config,
         "--outDir", str(out_dir), "--emptyOutDir"],
        cwd=str(_FRONTEND),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert proc.returncode == 0, (
        "前端构建失败：" + chr(10) + (proc.stdout or "") + (proc.stderr or "")
    )

    built = _files_under(out_dir)
    committed = _files_under(static_dir)
    assert built, "前端构建产物为空"

    built_only = sorted(set(built) - set(committed))
    committed_only = sorted(set(committed) - set(built))
    assert not built_only and not committed_only, (
        "静态产物与构建结果文件集合不一致："
        f"仅构建有={built_only}；仅入库有={committed_only}。"
        "请运行 frontend 的构建脚本并提交更新"
    )

    changed = [
        rel
        for rel in sorted(built)
        if _comparable_bytes(built[rel]) != _comparable_bytes(committed[rel])
    ]
    assert not changed, (
        f"静态产物内容已落后于前端源码：{changed}。"
        "请运行 frontend 的构建脚本并提交更新"
    )
