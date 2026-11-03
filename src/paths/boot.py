# -*- coding: utf-8 -*-
"""引导路径解析：``Boot`` 的 ``-Droot`` / ``-Ddata`` 落到真实目录。

boot 层只存原始值，解析规则集中在这里：相对 ``root`` 按当前目录、相对
``data`` 按 ``root``（与配置字段的相对路径语义一致）。
"""
from __future__ import annotations

from pathlib import Path

from ..core.bootstrap import Boot


def resolve_root(boot: Boot) -> Path:
    """项目根：``-Droot`` > 入口给的默认根。"""
    if boot.root is not None:
        return Path(boot.root).expanduser().resolve()
    return Path(boot.default_root).expanduser().resolve()


def resolve_data_dir(boot: Boot) -> Path:
    """``data/``：``-Ddata`` > ``<root>/data``。"""
    root = resolve_root(boot)
    if boot.data is None:
        return (root / "data").resolve()
    p = Path(boot.data)
    if not p.is_absolute():
        p = root / p
    return p.expanduser().resolve()


__all__ = ["resolve_data_dir", "resolve_root"]
