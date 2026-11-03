# -*- coding: utf-8 -*-
"""引导期事实：入口解析引导参数后交给 Session 的纯数据。

键名解析（``-D`` 的取值与校验）属于 CLI；目录布局属于 ``src.paths``；
配置装载属于 ``src.config``。本模块只定义字段与字段归一。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Boot:
    """一次启动的引导期事实。"""

    default_root: Path
    root: str | None = None
    data: str | None = None
    type_mode: str | None = None
    type_strict: str | None = None
    config_fail_fast: str | None = None
    config_file: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "default_root",
                           Path(self.default_root).expanduser())


__all__ = ["Boot"]
