# -*- coding: utf-8 -*-
"""路径工具：包含性判定与 ``..`` 检查（core 层，零内部依赖）。

审计 B1：同一条「根包含性」不变式此前在 origins / asset / vfs / webview
各写一份，且写法已分叉（``root not in path.parents`` 与 ``is_relative_to``
在 ``path == root`` 时结论不同）。此处是唯一实现。
"""
from __future__ import annotations

from pathlib import Path


def is_contained(target: Path, root: Path) -> bool:
    """``target`` 解析后是否落在 ``root`` 解析结果之内（**含根自身**）。

    替代 ``str(p).startswith(str(root))`` 那类字符串前缀比较：``..`` 与
    符号链接逃逸都会被拒。
    """
    try:
        return target.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def has_dotdot(rel: str) -> bool:
    """``rel`` 是否含 ``..`` 段（``\\`` 一律视作分隔符）。"""
    return ".." in str(rel or "").replace("\\", "/").split("/")


def norm_rel(rel: str, *, strip_md: bool = False) -> str:
    """rel 归一：``\\``→``/``、丢空段与 ``.``；``strip_md`` 时去 ``.md`` 后缀。"""
    s = str(rel or "").replace("\\", "/").strip()
    if strip_md and s.endswith(".md"):
        s = s[:-3]
    return "/".join(p for p in s.split("/") if p and p != ".")


def is_hidden_name(name: str) -> bool:
    """``content/`` 隐藏条目契约：以 ``.`` 开头的名字**保留**（不展示/不导出/不计入）。"""
    return str(name or "").startswith(".")


__all__ = ["has_dotdot", "is_contained", "is_hidden_name", "norm_rel"]
