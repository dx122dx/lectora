# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""本地贡献覆盖层：用户 / 脚本追加的**数据型**贡献。

落点 ``data/plugins/<ns>/contributions.json``（与插件配置同目录）。
覆盖层顶层键是 Kind 标识（省略命名空间按统一规则解析，落盘保留规范限定名）；
白名单与条目校验来自已注册 Kind 的 ``overlay_safe`` / 校验契约。旧复数类别键
不再接受。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from lectora.components.config import ConfigError
from lectora.components.contribution import (
    Contribution, ContributionKind, source_dynamic)
from lectora.components.contribution.registry import Contributions
from lectora.utils.identifier import Identifier, IdentifierError
from lectora.utils.json import write_json_atomic
from lectora.typecheck import FreeDict
from .settings import plugin_dir

#: 覆盖层文件名（位于插件自己的数据目录下，与插件目录里的声明互不相干）。
FILENAME = "contributions.json"


def overlay_path(data_dir: str | Path, ns: str) -> Path:
    """``<data_dir>/plugins/<ns>/contributions.json``（ns 校验走 plugin_dir）。"""
    return plugin_dir(data_dir, ns) / FILENAME


def _read_raw(path: Path) -> Any:
    """读覆盖层原始 JSON：不存在 / 空文件 → ``{}``；坏 JSON → ``ConfigError``。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise ConfigError(f"覆盖层读取失败 {path}：{e}") from e
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"覆盖层不是合法 JSON {path}：{e.msg}"
            f"（第 {e.lineno} 行第 {e.colno} 列）") from e


def _available(contributions: Contributions) -> str:
    return "、".join(k.qualified for k in contributions.kind_ids())


def _resolve_in_file(contributions: Contributions, key: Any,
                     where: str) -> ContributionKind:
    try:
        return contributions.resolve_kind(str(key))
    except (IdentifierError, ValueError) as e:
        raise ConfigError(
            f"{where} 里有未知类别 {key!r}"
            f"（可用：{_available(contributions)}）") from e


def _safe_kind(contributions: Contributions,
               kind: "Identifier | str") -> ContributionKind:
    """取类别并校验**可写**（动态层只放行数据型类别）。"""
    try:
        kind_def = contributions.resolve_kind(kind)
    except (IdentifierError, ValueError) as e:
        raise ConfigError(f"未知贡献类别：{kind!r}") from e
    if not kind_def.overlay_safe:
        allowed = "、".join(k.qualified for k in
                           contributions.overlay_kind_ids())
        raise ConfigError(
            f"类别 {kind_def.id.qualified} 不允许写入动态层"
            f"（只放行数据型类别：{allowed}）")
    if kind_def.from_items is None:
        raise ConfigError(f"类别 {kind_def.id.qualified} 不支持内联条目")
    return kind_def


def parse_overlay(raw: Any, ns: str, *, where: str,
                  contributions: Contributions) -> list[Contribution]:
    """覆盖层 JSON → 贡献（Kind 白名单与结构校验）。"""
    if raw is None:
        return []
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} 顶层必须是对象：{type(raw).__name__}")
    out: list[Contribution] = []
    seen: set[Identifier] = set()
    for key, value in raw.items():
        kind_def = _resolve_in_file(contributions, key, where)
        if kind_def.id in seen:
            raise ConfigError(
                f"{where} 中类别 {kind_def.id.qualified} 重复出现")
        seen.add(kind_def.id)
        if not kind_def.overlay_safe:
            allowed = "、".join(k.qualified for k in
                               contributions.overlay_kind_ids())
            raise ConfigError(
                f"{where} 不允许类别 {key!r}：覆盖层是数据文件，只放行数据型"
                f"类别（{allowed}）—— 引用型类别与脚本会把可执行引用注入进程")
        if kind_def.from_items is None:
            raise ConfigError(
                f"{where} 的类别 {kind_def.id.qualified} 不支持内联条目")
        items = _items_of(value, where=f"{where}.{key}", kind_def=kind_def)
        out.extend(kind_def.from_items(items, ns, source_dynamic(ns)))
    return out


def load_overlay(data_dir: str | Path, ns: str, *,
                 contributions: Contributions) -> list[Contribution]:
    """读某插件的覆盖层贡献（文件不存在 → ``[]``）。"""
    path = overlay_path(data_dir, ns)
    return parse_overlay(_read_raw(path), ns, where=f"overlay:{ns}",
                         contributions=contributions)


def _ident_of(kind_def: ContributionKind, ns: str, item: Any) -> Any:
    """一条内联条目的**身份**（换算失败 / 形态不符 → ``None``）。"""
    if not isinstance(item, dict) or kind_def.from_items is None:
        return None
    try:
        got = kind_def.from_items([item], ns, source_dynamic(ns))
    except (ConfigError, ValueError):
        return None
    return got[0].ident if got else None


def _find_index(items: list[FreeDict], kind_def: ContributionKind, ns: str,
                ident: Any) -> Optional[int]:
    """在条目数组里按身份定位（坏条目跳过 —— 留给读路径统一报错）。"""
    for i, old in enumerate(items):
        if _ident_of(kind_def, ns, old) == ident:
            return i
    return None


def _canonical_of(contributions: Contributions, key: Any) -> Optional[Identifier]:
    try:
        return contributions.resolve_kind(str(key)).id
    except (IdentifierError, ValueError):
        return None


def _find_raw_key(raw: dict[str, Any], kind_id: Identifier,
                  contributions: Contributions) -> Optional[str]:
    canonical = kind_id.qualified
    if canonical in raw:
        return canonical
    for key in raw:
        if _canonical_of(contributions, key) == kind_id:
            return str(key)
    return None


def upsert_overlay(data_dir: str | Path, ns: str, kind: "Identifier | str",
                   item: FreeDict, *, contributions: Contributions) -> Path:
    """把一条内联条目写进动态层（贡献 URI 面的**唯一写入口**）。"""
    kind_def = _safe_kind(contributions, kind)
    if not isinstance(item, dict):
        raise ConfigError(f"覆盖层条目必须是对象：{type(item).__name__}")
    ident = _ident_of(kind_def, ns, item)
    if ident is None:                   # 不变式：一条内联条目 = 一件贡献
        raise ConfigError("一条覆盖层条目必须恰好产出一件贡献")
    if ident.namespace != ns:
        raise ConfigError(
            f"动态层只能写本插件命名空间（{ns}）：条目标识是 {ident}")

    path = overlay_path(data_dir, ns)
    raw = _read_raw(path)
    if not isinstance(raw, dict):
        raise ConfigError(f"覆盖层顶层必须是对象：{path}")
    canonical = kind_def.id.qualified
    found = _find_raw_key(raw, kind_def.id, contributions)
    if found is None:
        key = canonical
        items: list[Any] = []
        raw[key] = items
    else:
        key = found
        if key != canonical:
            raw[canonical] = raw.pop(key)
            key = canonical
        items = raw[key]
    if not isinstance(items, list):
        raise ConfigError(f"覆盖层 {path} 的 {key!r} 不是数组")

    i = _find_index(items, kind_def, ns, ident)
    if kind_def.validate_item is not None:
        kind_def.validate_item(item, f"overlay/{ns}/{key}")
    if i is None:
        items.append(item)              # 新标识 → 追加
    else:
        items[i] = item                 # 同标识 → 替换

    write_json_atomic(path, raw)
    return path


def remove_overlay(data_dir: str | Path, ns: str, kind: str,
                   ident: Any, *, contributions: Contributions) -> bool:
    """按身份删掉一条动态条目；不存在 → ``False``（**不动文件**）。"""
    kind_def = _safe_kind(contributions, kind)
    path = overlay_path(data_dir, ns)
    raw = _read_raw(path)
    if not isinstance(raw, dict):
        raise ConfigError(f"覆盖层顶层必须是对象：{path}")
    found = _find_raw_key(raw, kind_def.id, contributions)
    if found is None:
        return False
    items = raw.get(found)
    if not isinstance(items, list):
        return False
    i = _find_index(items, kind_def, ns, ident)
    if i is None:
        return False
    items.pop(i)
    if not items:
        raw.pop(found, None)            # 空了不留空数组（文件里可能还有别的类别）
    write_json_atomic(path, raw)
    return True


def _items_of(value: Any, *, where: str,
              kind_def: ContributionKind) -> list[FreeDict]:
    """覆盖层取值必须是**内联条目数组**，逐条按 Kind 契约校验。"""
    if not isinstance(value, list):
        raise ConfigError(
            f"{where} 必须是数组（内联条目；覆盖层不指向文件）：{value!r}")
    out: list[FreeDict] = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            raise ConfigError(f"{where}[{i}] 必须是对象：{item!r}")
        if kind_def.validate_item is not None:
            kind_def.validate_item(item, f"{where}[{i}]")
        out.append(item)
    return out


__all__ = ["FILENAME", "overlay_path", "parse_overlay", "load_overlay",
           "upsert_overlay", "remove_overlay"]
