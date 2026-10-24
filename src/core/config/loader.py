# -*- coding: utf-8 -*-
"""配置装载：来源合并、引导键、``-c`` 键校验、原始值 → 字段值。

本模块是**纯函数层**，不持有任何状态，也不认识 ``AppConfig``：
输入原始 dict / 命令行覆盖，输出合并后的 dict 与按路径索引的字段值。
"""
from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any, Optional

from dotty_dict import dotty

from ...sentinels import MISSING
from .adapters import _to_path
from .contracts import ConfigRaw
from .fields import (ALL_FIELDS, FIELD_BY_PATH, FIELDS,
                     _lookup_nested, split_key)
from .io import deep_merge, read_json


# =========================================================================== #
# 引导键
# =========================================================================== #

_ROOT_KEY = "root"
_DATA_KEY = "data"

#: 引导键：只有 ``-D`` 能传（``cli/_reserved.py`` 的剥离阶段就把它们排除在
#: ``-c`` 之外——不认识、交 argparse 报错）。``type.mode`` / ``type.strict``
#: 必须早于 hook 安装点（``src/__init__.py``），取值与 ``typecheck`` 一致。
_BOOT_KEYS = (_ROOT_KEY, _DATA_KEY, "type.mode", "type.strict")


# =========================================================================== #
# 来源合并
# =========================================================================== #

def load_config(
    *,
    cli_overrides: Optional[dict[str, str]] = None,
    config_file: Optional[str | Path] = None,
    data_dir: Optional[str | Path] = None,
) -> dict:
    """按优先级加载配置，返回合并后的普通 dict。

    优先级（从低到高）：
        1. ``data_dir/config.json``（仅当 ``config_file`` 未指定时）
        2. ``config_file``（指定时完全替代上一个来源）
        3. ``cli_overrides``（``-cKEY=VALUE`` 形式，字典键支持 ``.`` 嵌套）
    """
    merged: dict = {}

    if config_file is None and data_dir is not None:
        default_cfg = Path(data_dir) / "config.json"
        if default_cfg.is_file():
            merged = deep_merge(merged, read_json(default_cfg))

    if config_file is not None:
        merged = deep_merge(merged, read_json(config_file))

    if cli_overrides:
        d = dotty(merged)
        for k, v in cli_overrides.items():
            d[k] = v
        merged = d.to_dict()

    # 外部文档边界校验（已知键宽容，未知键放行；失败只记录、不改数据）
    from ...typecheck import check_meta
    check_meta(merged, ConfigRaw, where="config.json")

    return merged


# =========================================================================== #
# 引导字段
# =========================================================================== #

def validate_overrides(overrides: dict[str, str]) -> None:
    """校验 ``-c`` 键：只接受引导键（仅 ``-D``）与 FIELDS 里的任意 path。

    引导键不在「可用」提示里列（CLI 层不剥离 ``-c`` 的引导键）。
    """
    all_keys = [".".join(p) for p, _ in ALL_FIELDS]
    hint_keys = [k for k in all_keys if k not in _BOOT_KEYS]
    for k in overrides:
        path = split_key(k)
        if not path:
            raise ValueError(
                f"空的 -c 键：{k!r}"
                f"（正确形式：-cKEY=VALUE）")
        if len(path) == 1 and path[0] in _BOOT_KEYS:
            continue
        if path not in FIELD_BY_PATH:
            sugg = difflib.get_close_matches(
                k, hint_keys, n=3, cutoff=0.5)
            hint = (f"；是否想输入：{' 或 '.join(sugg)}"
                    if sugg else "")
            raise ValueError(
                f"未知的 -c 键：{k}{hint}\n"
                f"    可用：{', '.join(hint_keys)}")


def resolve_root(overrides: dict, root: str | Path | None) -> Path:
    """项目根目录：``-Droot`` > 显式 ``root`` > 当前工作目录。"""
    if _ROOT_KEY in overrides:
        return _to_path(overrides[_ROOT_KEY], Path.cwd(), False)
    if root is not None:
        return _to_path(root, Path.cwd(), False)
    return Path.cwd().expanduser().resolve()


def resolve_data_dir(overrides: dict, project_root: Path) -> Path:
    """确定 data_dir 用于定位 data/config.json。

    只接受 ``-Ddata=...`` 与内置默认（**不**从 data/config.json
    里读 data —— 那会形成引导循环）。
    """
    raw = overrides.get(_DATA_KEY)
    if raw is not None:
        return _to_path(raw, project_root, True)
    return (project_root / "data").resolve()


# =========================================================================== #
# 原始 dict → 字段值
# =========================================================================== #

def check_sections(raw: dict) -> None:
    """已知顶层段必须是对象。

    非对象时 ``_lookup_nested`` 会静默取不到值、整段回落默认，
    问题只会表现为「我配的没生效」。
    """
    for section, table in FIELDS.items():
        if not isinstance(table, dict):
            continue
        value = raw.get(section, MISSING)
        if value is not MISSING and not isinstance(value, dict):
            raise ValueError(f"{section} 必须是对象")


def load_values(raw: dict, root: Path) -> dict[tuple[str, ...], Any]:
    """逐字段 adapt + validate，返回 ``{path: value}``。

    字段错误统一包成 ``{id} 无效：…``（值可能来自 ``-c`` / ``--config`` /
    ``data/config.json``，所以不写 ``-c`` 前缀）。
    """
    values: dict[tuple[str, ...], Any] = {}
    for path, f in ALL_FIELDS:
        value = _lookup_nested(raw, path)
        if value is MISSING:
            value = f.default
        try:
            value = f.type.adapt(value, root=root)
            if f.validator is not None:
                value = f.validator(value)
        except ValueError as e:
            dotted = ".".join(path)
            raise ValueError(f"{dotted} 无效：{e}") from e
        values[path] = value
    return values


__all__ = [
    "_ROOT_KEY", "_DATA_KEY", "_BOOT_KEYS",
    "load_config", "validate_overrides",
    "resolve_root", "resolve_data_dir",
    "check_sections", "load_values",
]
