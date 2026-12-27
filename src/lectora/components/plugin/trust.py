# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件信任：内容 hash + trusted.json + 交互询问。"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NotRequired, TypedDict, cast

from lectora.typecheck import FreeDict, check_meta

from .declarations import summarize
from .manifest import PluginManifest
from .root import PluginRoot


class TrustEntry(TypedDict, total=False):
    """trusted.json 单条记录的已知键。"""

    hash: str
    version: str
    trusted_at: str


def compute_hash(root: PluginRoot) -> str:
    """插件内容 hash：所有文件的 (rel, sha256) 排序后再哈希。

    与具体存储形式（文件夹 / zip）无关，只依赖内容。
    """
    h = hashlib.sha256()
    for rel, data in sorted(root.iter_files(), key=lambda x: x[0]):
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(hashlib.sha256(data).digest())
        h.update(b"\0")
    return "sha256:" + h.hexdigest()


def load_trusted(path: Path) -> FreeDict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    # 已知键宽容校验每条记录（失败只记录、不改数据）
    for name, entry in data.items():
        if isinstance(entry, dict):
            check_meta(cast(FreeDict, entry), TrustEntry,
                       where=f"trusted.json:{name}")
    return data


def save_trusted(path: Path, data: FreeDict) -> None:
    """原子写（半写会留下坏 JSON，``load_trusted`` 会整体放弃该表）。"""
    for name, entry in data.items():
        if isinstance(entry, dict):
            check_meta(cast(FreeDict, entry), TrustEntry,
                       where=f"trusted.json:{name}")
    from lectora.utils.json import write_json_atomic
    write_json_atomic(path, data)


def is_trusted(name: str, hash_: str, table: FreeDict) -> bool:
    entry = table.get(name)
    return bool(entry) and entry.get("hash") == hash_


def make_trusted_entry(hash_: str, version: str) -> TrustEntry:
    return {
        "hash": hash_,
        "version": version,
        "trusted_at": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
    }


def ask_user(name: str, manifest: PluginManifest,
             root: PluginRoot, deps_ok: bool,
             hash_: str = "", *, contributions: Any = None) -> bool:
    """交互询问。非交互 stdin → 返回 False（fail-closed）。

    信任即放行：插件代码随后以宿主进程权限运行，因此把来源、指纹、
    声明与依赖状态一次性摆出来，由用户决定是否加载。
    """
    from lectora.utils.console import ask_confirm, console, err_console

    if not sys.stdin.isatty():
        err_console.print(
            f"[yellow]  ⚠ 插件 {name} 未信任且 stdin 非交互，已跳过[/yellow]"
        )
        return False

    decls = summarize(manifest.provides, contributions=contributions)
    deps = "[green]OK[/green]" if deps_ok else "[red]缺失（可能影响功能）[/red]"

    console.print()
    console.print("[yellow]发现未信任的插件：[/yellow]")
    console.print(f"  名称    : [cyan]{manifest.id}[/cyan]")
    console.print(f"  版本    : {manifest.version}")
    console.print(f"  来源    : [dim]{root.display_path()}[/dim]")
    if hash_:
        console.print(f"  内容指纹: [dim]{hash_}[/dim]")
    if manifest.description:
        console.print(f"  描述    : {manifest.description}")
    if manifest.author:
        console.print(f"  作者    : {manifest.author}")
    if not decls:
        console.print("  声明    : （无）")
    for label, items in decls:
        console.print(f"  声明{label}: {', '.join(items)}")
    if manifest.requires:
        req = "、".join(f"{pid} {spec}".strip()
                        for pid, spec in manifest.requires.items())
        console.print(f"  需要    : {req}")
    console.print(f"  依赖状态: {deps}")

    return ask_confirm("信任并加载该插件？")