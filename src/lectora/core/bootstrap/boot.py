# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""引导期事实：启动参数解析成**合法值**后交给 Session 的纯数据。

键名解析（``-D`` 的取值与校验）属于 CLI；本模块只负责「文本 → 值」的装配：
相对路径在这里落到绝对路径（``root`` 相对当前目录、``data`` 相对 ``root``、
``config.file`` 相对当前目录），快照里永远不含相对路径。配置装载属于
``lectora.components.config``，目录布局属于 ``lectora.components.paths``。
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Mapping, Sequence, cast

from lectora.typecheck import FreeDict
from lectora.utils.config import AdaptFallback, Field, Problem
from .schema import boot_schema
from .structure import BOOT_FIELDS

if TYPE_CHECKING:
    from .schema import BootSnapshot

_PATH_KEYS = ("root", "data", "config.file")


class Boot:
    """一次启动的引导期事实：快照 + 诊断。

    ``snapshot`` 是已校验的合法值（路径绝对、模式属于枚举、布尔已解析）；
    ``problems`` 说明哪些 ``-D`` 输入被拒绝并回落——是否因此终止由调用方决定。
    """

    snapshot: "BootSnapshot"
    problems: list[Problem]

    def __init__(self, snapshot: "BootSnapshot",
                 problems: Sequence[Problem] = ()) -> None:
        self.snapshot = snapshot
        self.problems = list(problems)


def load_boot(defines: Mapping[str, str], *,
              default_root: Path | str) -> Boot:
    """``-D`` 键值 → :class:`Boot`；非法值记一条诊断并回落到合法值。"""
    problems: list[Problem] = []
    root = _resolve_dir("root", defines.get("root"), Path(default_root),
                        Path.cwd(), problems)
    data = _resolve_dir("data", defines.get("data"), root / "data",
                        root, problems)
    config_file = _resolve_optional("config.file",
                                    defines.get("config.file"),
                                    Path.cwd(), problems)

    raw: FreeDict = {"root": root, "data": data}
    if config_file is not None:
        raw["config"] = {"file": config_file}

    rest = {k: v for k, v in defines.items() if k not in _PATH_KEYS}
    value_problems, snapshot = boot_schema.load(raw, rest, root=root)
    return Boot(snapshot, problems + value_problems)


def _resolve_dir(key: str, text: str | None, fallback: Path,
                 base: Path, problems: list[Problem]) -> Path:
    """解析一条必需路径：基准由调用点给出，失败回落到 ``fallback``。"""
    field = cast(Field, BOOT_FIELDS[key])
    raw = text if text is not None else fallback
    try:
        return field.type.adapt(raw, root=base)
    except AdaptFallback as e:
        problems.append(Problem(path=key, reason=f"无效：{e.message}",
                                fallback=fallback))
        return fallback


def _resolve_optional(key: str, text: str | None,
                      base: Path, problems: list[Problem]) -> Path | None:
    """解析一条可选路径；空文本 / 未给 = 没有。"""
    if text is None:
        return None
    field = cast(Field, BOOT_FIELDS[key])
    try:
        return field.type.adapt(text, root=base)
    except AdaptFallback as e:
        problems.append(Problem(path=key, reason=f"无效：{e.message}",
                                fallback=None))
        return None


__all__ = ["Boot", "load_boot"]
