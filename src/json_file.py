# -*- coding: utf-8 -*-
"""``JsonFile``：绑定单个 JSON 文件的 dot-accessor。

一个 ``JsonFile`` 只服务一个文件路径，把三件事绑在一个对象上：

- ``path``        来自哪个文件（便于定位 / 打印）
- dotty 风格访问  ``f["a.b.c"]`` / ``f["a.b.c"] = v`` / ``"a.b" in f`` / ``f.get(...)``
- ``flush()``     原子写回（``write_json_atomic``）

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

from .core.config import read_json, write_json_atomic

__all__ = ["JsonFile"]


class JsonFile:
    """单文件 dot-accessor。"""

    __slots__ = ("_path", "_dotty")

    def __init__(self, path: Path | str,
                 data: Optional[dict] = None) -> None:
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
    def data(self) -> dict:
        """底层 dict（live；改动反映到下一次 flush）。"""
        return self._dotty.to_dict()

    @property
    def path(self) -> Path:
        return self._path

    def __repr__(self) -> str:
        keys = list(self._dotty.to_dict())
        return f"JsonFile(path={str(self._path)!r}, keys={keys})"