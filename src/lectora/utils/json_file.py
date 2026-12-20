# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``JsonFile``：绑定单个 JSON 文件的 dot-accessor。

一个 ``JsonFile`` 只服务一个文件路径，把两件事绑在一个对象上：

- dotty 风格访问  ``f["a.b.c"]`` / ``f["a.b.c"] = v`` / ``"a.b" in f`` / ``f.get(...)``
- ``flush()``     原子写回（``write_json_atomic``）

文件路径只留在 ``_path`` 里供 ``flush`` 用：该对象会交给插件，对外不暴露
磁盘位置。

它同时被两个入口返回：

- ``ctx.constants`` —— 当前源的 ``constants.json``
  （路径由 ``assets_dir/local/sources/<ns>/<name>/constants.json`` 推出）
- ``json://assets/<path>`` —— 任意 JSON 文件（``JsonRunner``）

两处返回同一类型，调用方不需要区分"这是 constants 还是普通 JSON"。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from dotty_dict import dotty

from ..typecheck import FreeDict
from .json import read_json, write_json_atomic

__all__ = ["JsonFile"]


class JsonFile:
    """单文件 dot-accessor。"""

    __slots__ = ("_path", "_dotty")

    def __init__(self, path: Path | str,
                 data: Optional[FreeDict] = None) -> None:
        self._path = Path(path)
        self._dotty = dotty(dict(data) if data else {})

    # ------------------------------------------------------------------ #
    # 工厂
    # ------------------------------------------------------------------ #

    @classmethod
    def from_file(cls, path: Path | str) -> "JsonFile":
        """从 ``path`` 读；文件不存在 → 空 ``{}``（不报错）。"""
        p = Path(path)
        if p.is_file():
            return cls(p, read_json(p))
        return cls(p, {})

    @classmethod
    def empty(cls, path: Path | str) -> "JsonFile":
        """空实例（不读盘；``flush()`` 时才创建文件）。"""
        return cls(Path(path), {})

    # ------------------------------------------------------------------ #
    # 读写
    # ------------------------------------------------------------------ #

    def __getitem__(self, dotted: str) -> Any:
        return self._dotty[dotted]

    def __setitem__(self, dotted: str, value: Any) -> None:
        self._dotty[dotted] = value

    def __contains__(self, dotted: str) -> bool:
        try:
            self._dotty[dotted]
            return True
        except (KeyError, TypeError):
            return False

    def get(self, dotted: str, default: Any = None) -> Any:
        try:
            return self._dotty[dotted]
        except (KeyError, TypeError):
            return default

    # ------------------------------------------------------------------ #
    # 落盘
    # ------------------------------------------------------------------ #

    def flush(self) -> None:
        """原子写回磁盘（父目录自动创建）。"""
        write_json_atomic(self._path, self._dotty.to_dict())

    # ------------------------------------------------------------------ #
    # 视图
    # ------------------------------------------------------------------ #

    @property
    def data(self) -> FreeDict:
        """底层 dict（live；改动反映到下一次 flush）。"""
        return self._dotty.to_dict()

    def __repr__(self) -> str:
        # 不打印磁盘路径：插件会拿到同一个对象，绝对路径属于宿主机密。
        keys = list(self._dotty.to_dict())
        return f"JsonFile(keys={keys})"