# -*- coding: utf-8 -*-
"""配置装载：来源合并、引导键、``-c`` 键校验、原始值 → 字段值。

本模块是**纯函数层**，不持有任何状态，也不认识 ``AppConfig``：
输入原始 dict / 命令行覆盖，输出合并后的 dict 与按路径索引的字段值。
"""
from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any, Collection, Iterable, Optional, Sequence

from dotty_dict import dotty

from ..core.console import get_logger
from ..core.util.json import deep_merge, read_json
from ..sentinels import MISSING, UNSET
from .errors import ConfigAdaptFallback, ConfigError, ConfigProblem
from .fields import (ALL_FIELDS, FIELD_BY_PATH, FIELDS, Field, _lookup_nested,
                     split_key)

_log = get_logger("config")


# =========================================================================== #
# 来源合并
# =========================================================================== #

def load_config(
    *,
    cli_overrides: Optional[dict[str, str]] = None,
    config_file: Optional[str | Path] = None,
    data_dir: Optional[str | Path] = None,
    problems: Optional[list[ConfigProblem]] = None,
) -> dict:
    """按优先级加载配置，返回合并后的普通 dict。

    优先级（从低到高）：
        1. ``data_dir/config.json``（仅当 ``config_file`` 未指定时）
        2. ``config_file``（指定时完全替代上一个来源）
        3. ``cli_overrides``（``-cKEY=VALUE`` 形式，字典键支持 ``.`` 嵌套）

    ``problems``：合并期发现的问题往里追加（如文件里某段不是对象，命令行覆盖
    把它替换了）——诊断要留痕，不能被覆盖悄悄抹掉。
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
            try:
                d[k] = v
            except TypeError:
                # 文件里该路径上不是对象（如 ``"plugin": "sb"``）：命令行覆盖
                # 优先，把这一层换掉；换掉前的形态问题要留痕。
                parent, _, leaf = k.rpartition(".")
                if problems is not None and parent:
                    problems.append(ConfigProblem(
                        path=parent,
                        reason=f"不是对象（实际是 "
                               f"{_dig(merged, parent).__class__.__name__}）",
                        note="已被命令行覆盖替换，原值失效"))
                if parent:
                    d[parent] = {leaf: v}
                else:
                    d[k] = v
        merged = d.to_dict()

    return merged


def _dig(data: dict, path: str) -> Any:
    """按点分路径取值（取不到返回 ``None``）。"""
    cur: Any = data
    for seg in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(seg)
    return cur


# =========================================================================== #
# 引导字段
# =========================================================================== #

def validate_overrides(overrides: dict[str, str]) -> None:
    """校验 ``-c`` 键：只接受 FIELDS 里的配置路径。

    引导键不属于配置键，``-c`` 写出时按未知键拒绝（提示里也不列）。
    """
    all_keys = [".".join(p) for p, _ in ALL_FIELDS]
    for k in overrides:
        path = split_key(k)
        if not path:
            raise ValueError(
                f"空的 -c 键：{k!r}"
                f"（正确形式：-cKEY=VALUE）")
        if path not in FIELD_BY_PATH:
            sugg = difflib.get_close_matches(
                k, all_keys, n=3, cutoff=0.5)
            hint = (f"；是否想输入：{' 或 '.join(sugg)}"
                    if sugg else "")
            raise ValueError(
                f"未知的 -c 键：{k}{hint}\n"
                f"    可用：{', '.join(all_keys)}")


# =========================================================================== #
# 原始 dict → 字段值
# =========================================================================== #

def render_problems(problems: Sequence[ConfigProblem], *,
                    strict: bool = False) -> str:
    """诊断列表 → 文本（严格模式只说问题本身，不提回落）。"""
    return "配置文件校验失败。\n  " + "\n  ".join(p.text(strict=strict) for p in problems)


def report_problems(problems: Sequence[ConfigProblem]) -> None:
    """逐条告警：走正常 logger，由 Session 在日志就绪后调用。"""
    for problem in problems:
        _log.warning("%s", problem.text())


def check_structure(raw: dict, *,
                    injected: Iterable[str] = ()) -> list[ConfigProblem]:
    """按 ``FIELDS`` 键树走一遍：未知键 / 段形态异常 → 诊断条目。

    不抛错、不改 raw：被忽略的段在下游 ``_lookup_nested`` 里自然取不到值，
    从而回落该字段的默认值。

    ``injected`` 是命令行注入的键（``-c`` / ``-D``）：``root`` / ``data`` 这类
    引导键不属于配置键树，不算未知键。
    """
    problems: list[ConfigProblem] = []
    _walk(raw, FIELDS, (), _injected_top(injected), problems)
    return problems


def _injected_top(keys: Iterable[str]) -> set[str]:
    """命令行注入、且不属于 FIELDS 的顶层键（root / data）。"""
    out: set[str] = set()
    for k in keys:
        path = split_key(k)
        if path and path not in FIELD_BY_PATH:
            out.add(path[0])
    return out


def _walk(raw: dict, table: dict, prefix: tuple[str, ...],
          allow: Collection[str], problems: list[ConfigProblem]) -> None:
    for key, value in raw.items():
        if not prefix and key in allow:
            continue
        child = table.get(key)
        path = ".".join(prefix + (key,))
        if child is None:
            sugg = difflib.get_close_matches(
                key, list(table), n=1, cutoff=0.6)
            problems.append(ConfigProblem(
                path=path, reason="是未知配置键",
                hint=(f"（是否想输入：{'.'.join(prefix + (sugg[0],))}）"
                      if sugg else "")))
            continue
        if isinstance(child, dict):
            if not isinstance(value, dict):
                problems.append(ConfigProblem(
                    path=path,
                    reason=f"必须是对象，实际是 {type(value).__name__}",
                    note="已忽略该段，其下字段回落默认值"))
                continue
            _walk(value, child, prefix + (key,), (), problems)


def load_values(raw: dict, root: Path, *,
                cli_paths: Collection[tuple[str, ...]] = ()) \
        -> tuple[dict[tuple[str, ...], Any], list[ConfigProblem]]:
    """逐字段 adapt + validate，返回 ``({path: value}, 诊断列表)``。

    值不合形态时（适配器 / validator 抛 ``ConfigAdaptFallback``）**回落**：回落值
    取信号里的替代值，没有就用 ``Field.default``，再走一遍 adapt + validator
    （与「字段缺失」同一条路径）。配置写错不该让程序起不来。

    ``cli_paths`` 是命令行覆盖的字段路径：它们的值是**文本**，先经
    ``from_cli`` 解码再 adapt。
    """
    values: dict[tuple[str, ...], Any] = {}
    problems: list[ConfigProblem] = []
    for path, f in ALL_FIELDS:
        value = _lookup_nested(raw, path)
        if value is MISSING:
            value = f.default
        try:
            if path in cli_paths and isinstance(value, str):
                value = f.type.from_cli(value)
            value = f.type.adapt(value, root=root)
            if f.validator is not None:
                value = f.validator(value)
        except ConfigAdaptFallback as e:
            dotted = ".".join(path)
            fallback = f.default if e.value is UNSET else e.value
            problems.append(ConfigProblem(
                path=dotted, reason=f"无效：{e.message}", fallback=fallback))
            value = _reflow(f, fallback, dotted, root)
        values[path] = value
    return values, problems


def _reflow(f: Field, fallback: Any, dotted: str, root: Path) -> Any:
    """回落值再走一遍 adapt + validator；回落值本身也不可用 = 程序错误。"""
    try:
        value = f.type.adapt(fallback, root=root)
        if f.validator is not None:
            value = f.validator(value)
        return value
    except ConfigAdaptFallback as e:
        raise ConfigError(f"{dotted} 的默认值无法使用：{e.message}") from e


__all__ = [
    "load_config", "validate_overrides",
    "check_structure", "load_values",
    "render_problems", "report_problems",
]
