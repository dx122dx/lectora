# -*- coding: utf-8 -*-
"""插件信任：内容 hash + trusted.json + 交互询问。"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, NotRequired, TypedDict

from ..sandbox import BOUNDARY_NOTICE
from ..sandbox.requires import merge_trees, render_tree
from .kinds import summarize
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


def load_trusted(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    # 已知键宽容校验每条记录（失败只记录、不改数据）
    from ..typecheck import check_meta
    for name, entry in data.items():
        if isinstance(entry, dict):
            check_meta(entry, TrustEntry, where=f"trusted.json:{name}")
    return data


def save_trusted(path: Path, data: dict) -> None:
    """原子写（半写会留下坏 JSON，``load_trusted`` 会整体放弃该表）。"""
    from ..core.config import write_json_atomic
    write_json_atomic(path, data)


def is_trusted(name: str, hash_: str, table: dict) -> bool:
    entry = table.get(name)
    return bool(entry) and entry.get("hash") == hash_


def make_trusted_entry(hash_: str, version: str) -> dict:
    return {
        "hash": hash_,
        "version": version,
        "trusted_at": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
    }


def ask_user(name: str, manifest: PluginManifest,
             root: PluginRoot, deps_ok: bool,
             hash_: str = "",
             proxied: Mapping[str, Any] | None = None) -> bool:
    """交互询问。非交互 stdin → 返回 False（fail-closed）。

    ``proxied`` 是用户配置里的模块树：信任前把「插件申请了什么」「与用户
    配置合并后放宽了哪几处」一起摆出来——并集合并会把用户收窄过的节点
    重新打开，不说清楚就等于替用户做了决定。
    """
    from ..core.console import ask_confirm, console, err_console

    if not sys.stdin.isatty():
        err_console.print(
            f"[yellow]  ⚠ 插件 {name} 未信任且 stdin 非交互，已跳过[/yellow]"
        )
        return False

    decls = summarize(manifest.declarations)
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
    _print_sandbox(console, manifest, proxied)
    console.print(f"  依赖状态: {deps}")

    return ask_confirm("信任并加载该插件？")


def _print_sandbox(c: Any, manifest: PluginManifest,
                   proxied: Mapping[str, Any] | None) -> None:
    requires = manifest.sandbox_requires
    if not requires:
        c.print("  沙箱申请: （无，只用默认名单）")
    else:
        lines = render_tree(requires)
        c.print(f"  沙箱申请: [yellow]{lines[0]}[/yellow]")
        for line in lines[1:]:
            c.print(f"            [yellow]{line}[/yellow]")
        try:
            _merged, notes = merge_trees(proxied or {}, requires)
        except ValueError as e:
            c.print(f"  名单冲突: [red]{e}[/red]")
        else:
            for note in notes:
                c.print(f"  名单变化: [yellow]{note}[/yellow]")
    c.print(f"  沙箱说明: [dim]{BOUNDARY_NOTICE}[/dim]")