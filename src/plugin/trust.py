# -*- coding: utf-8 -*-
"""插件信任：内容 hash + trusted.json + 交互询问。"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import NotRequired, TypedDict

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
             hash_: str = "") -> bool:
    """交互询问。非交互 stdin → 返回 False（fail-closed）。"""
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
    if manifest.sandbox_allow:
        console.print(
            f"  沙箱豁免: [yellow]{', '.join(manifest.sandbox_allow)}[/yellow]")
        risks = _risk_kinds(manifest.sandbox_allow)
        if risks:
            console.print(f"  豁免风险: [red]{', '.join(risks)}[/red]")
    console.print(f"  依赖状态: {deps}")

    return ask_confirm("信任并加载该插件？")


#: 沙箱豁免的风险归类：只用于确认界面提示，不参与判定。
_RISK = {
    "socket": "网络", "urllib": "网络", "http": "网络", "ftplib": "网络",
    "ssl": "网络", "requests": "网络", "aiohttp": "网络", "websockets": "网络",
    "os": "文件系统 / 进程", "pathlib": "文件系统", "shutil": "文件系统",
    "tempfile": "文件系统", "glob": "文件系统", "io": "文件系统",
    "zipfile": "文件系统", "yaml": "文件系统（可读任意文件）",
    "subprocess": "进程", "multiprocessing": "进程", "threading": "线程",
    "ctypes": "底层接口", "sys": "运行时",
}


def _risk_kinds(allow: list[str]) -> list[str]:
    kinds: list[str] = []
    for name in allow:
        kind = _RISK.get(name) or _RISK.get(name.split(".")[0])
        if kind and kind not in kinds:
            kinds.append(kind)
    return kinds