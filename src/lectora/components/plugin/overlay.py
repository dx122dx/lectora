# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""本地贡献覆盖层：用户 / 脚本追加的**数据型**贡献。

落点 ``data/plugins/<ns>/contributions.json``（与插件配置同目录，见
``plugin/settings.py::plugin_dir`` —— 路径拼装与 ns 形态校验全仓只此一处）。

**为什么落 data 而不是 assets**：判据是「谁管理、能不能重建」——``assets`` 是
缓存 / 插件 / 模块多方管理的**可重建资源**（删了顶多重下），而「我要追加速读谷的
第 3 本书」是**用户意图**，不可重建，属于 ``data``（主体管理的明确文件）。

**为什么要有这一层**：脚本给插件「加一本书」（新增一条数据源）时不能写插件目录
—— 插件目录是代码、参与信任指纹（``compute_hash``），写它会让每次操作都要求
重新确认信任。数据型贡献因此落在插件自己的数据目录里：插件自带声明保持只读、
指纹稳定，本地条目与插件自带条目在列表 / 详情里同样可见，靠 ``source`` 标注
区分来源。

**安全红线**：覆盖层是**数据文件**，只放行类别表里 ``overlay_safe`` 的类别
（数据源 / 导出格式）。出现引用型类别（modules / bundles）或脚本一律
``ConfigError`` —— 否则「放个 JSON 进去」就等于往进程里注入可执行引用。

**与 ``provides`` 的差别**：键（复数类别名）与换算口径共用（同一个
``items_to_contributions``），但取值是**内联条目数组**而不是文件路径数组 ——
覆盖层要能自包含，不再指向第二个文件。写入只经 :func:`upsert_overlay`
（由贡献 URI 面调用，见 ``resource/origins.py::_resolve_contribution``），
命名空间固定为所属插件、禁止跨命名空间写入。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from lectora.components.config import ConfigError
from lectora.utils.json import write_json_atomic
from lectora.typecheck import FreeDict, check_meta
from .contribution import Contribution, source_dynamic
from .kinds import (KIND_SPECS, KIND_SPECS_BY_KEY, items_to_contributions,
                    overlay_keys)
from .settings import plugin_dir

#: 覆盖层文件名（位于插件自己的数据目录下，与插件目录里的声明互不相干）。
FILENAME = "contributions.json"


def overlay_path(data_dir: str | Path, ns: str) -> Path:
    """``<data_dir>/plugins/<ns>/contributions.json``。

    ``ns`` 形态由 :func:`..plugin.settings.plugin_dir` 唯一校验（拒绝空 / ``..`` /
    路径分隔符）—— 这是个**可写**路径，不自己再写一遍拼装与校验。
    """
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


def parse_overlay(raw: Any, ns: str, *, where: str) -> list[Contribution]:
    """覆盖层 JSON → 贡献（白名单与结构校验；读取与写入共用同一条口径）。"""
    if raw is None:
        return []
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} 顶层必须是对象：{type(raw).__name__}")
    out: list[Contribution] = []
    for key, value in raw.items():
        spec = KIND_SPECS_BY_KEY.get(str(key))
        if spec is None:
            raise ConfigError(
                f"{where} 里有未知类别 {key!r}"
                f"（可用：{'、'.join(sorted(KIND_SPECS_BY_KEY))}）")
        if not spec.overlay_safe:
            raise ConfigError(
                f"{where} 不允许类别 {key!r}：覆盖层是数据文件，只放行数据型"
                f"类别（{'、'.join(overlay_keys())}）—— 引用型类别与脚本会把"
                f"可执行引用注入进程")
        items = _items_of(value, where=f"{where}.{key}",
                          schema=spec.item_schema)
        out.extend(items_to_contributions(spec.kind, items, ns,
                                         source=source_dynamic(ns)))
    return out


def load_overlay(data_dir: str | Path, ns: str) -> list[Contribution]:
    """读某插件的覆盖层贡献（文件不存在 → ``[]``）。

    失败**抛错不吞**：覆盖层是声明式数据，坏了必须让人看见 —— 静默忽略的表现
    是「我加的那本书莫名不见了」。调用方（loader）会把它记进插件状态。
    """
    path = overlay_path(data_dir, ns)
    return parse_overlay(_read_raw(path), ns, where=f"overlay:{ns}")


def _safe_spec(kind: str) -> Any:
    """取类别规格并校验**可写**（动态层只放行数据型类别）。"""
    spec = KIND_SPECS.get(kind)
    if spec is None:
        raise ConfigError(f"未知贡献类别：{kind!r}")
    if not spec.overlay_safe:
        raise ConfigError(
            f"类别 {spec.key!r} 不允许写入动态层（只放行数据型类别："
            f"{'、'.join(overlay_keys())}）")
    return spec


def _ident_of(kind: str, ns: str, item: Any) -> Any:
    """一条内联条目的**身份**（换算失败 / 形态不符 → ``None``）。"""
    if not isinstance(item, dict):
        return None
    try:
        got = items_to_contributions(kind, [item], ns,
                                    source=source_dynamic(ns))
    except (ConfigError, ValueError):
        return None
    return got[0].ident if got else None


def _find_index(items: list[FreeDict], kind: str, ns: str,
                ident: Any) -> Optional[int]:
    """在条目数组里按身份定位（坏条目跳过 —— 留给读路径统一报错）。"""
    for i, old in enumerate(items):
        if _ident_of(kind, ns, old) == ident:
            return i
    return None


def upsert_overlay(data_dir: str | Path, ns: str, kind: str,
                   item: FreeDict) -> Path:
    """把一条内联条目写进动态层（贡献 URI 面的**唯一写入口**）。

    - 只接受数据型类别（白名单与读取同源）；
    - 条目换算出的标识必须落在 ``ns`` 里 —— 挡住 ``name: "other:x"`` 这类
      跨命名空间注入；
    - 同标识**替换**、否则追加；写盘走 ``write_json_atomic``（原子写）。

    返回写入的文件路径。
    """
    spec = _safe_spec(kind)
    if not isinstance(item, dict):
        raise ConfigError(f"覆盖层条目必须是对象：{type(item).__name__}")
    ident = _ident_of(kind, ns, item)
    if ident is None:                   # 不变式：一条内联条目 = 一件贡献
        raise ConfigError("一条覆盖层条目必须恰好产出一件贡献")
    if ident.namespace != ns:
        raise ConfigError(
            f"动态层只能写本插件命名空间（{ns}）：条目标识是 {ident}")

    path = overlay_path(data_dir, ns)
    raw = _read_raw(path)
    if not isinstance(raw, dict):
        raise ConfigError(f"覆盖层顶层必须是对象：{path}")
    items = raw.get(spec.key)
    if items is None:
        items = []
        raw[spec.key] = items
    if not isinstance(items, list):
        raise ConfigError(f"覆盖层 {path} 的 {spec.key!r} 不是数组")

    i = _find_index(items, kind, ns, ident)
    if spec.item_schema is not None:
        check_meta(item, spec.item_schema,
                   where=f"overlay/{ns}/{spec.key}")
    if i is None:
        items.append(item)              # 新标识 → 追加
    else:
        items[i] = item                 # 同标识 → 替换

    write_json_atomic(path, raw)
    return path


def remove_overlay(data_dir: str | Path, ns: str, kind: str,
                   ident: Any) -> bool:
    """按身份删掉一条动态条目；不存在 → ``False``（**不动文件**）。

    ``ident`` 收 :class:`lectora.utils.identifier.Identifier`（调用方已完成解析与
    命名空间校验）—— 与 :func:`upsert_overlay` 的"按条目换算身份"互补。
    """
    spec = _safe_spec(kind)
    path = overlay_path(data_dir, ns)
    raw = _read_raw(path)
    if not isinstance(raw, dict):
        raise ConfigError(f"覆盖层顶层必须是对象：{path}")
    items = raw.get(spec.key)
    if not isinstance(items, list):
        return False
    i = _find_index(items, kind, ns, ident)
    if i is None:
        return False
    items.pop(i)
    if not items:
        raw.pop(spec.key, None)         # 空了不留空数组（文件里可能还有别的类别）
    write_json_atomic(path, raw)
    return True


def _items_of(value: Any, *, where: str,
              schema: Any = None) -> list[FreeDict]:
    """覆盖层的取值必须是**内联条目数组**（与 ``provides`` 的文件路径数组不同）。

    条目按类别契约（``KindSpec.item_schema``）做已知键校验：覆盖层是手写文件，
    坏键在这里就要有记录，不能等到换算成 ``Contribution`` 才炸。
    """
    if not isinstance(value, list):
        raise ConfigError(
            f"{where} 必须是数组（内联条目；覆盖层不指向文件）：{value!r}")
    out: list[FreeDict] = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            raise ConfigError(f"{where}[{i}] 必须是对象：{item!r}")
        check_meta(item, schema, where=f"{where}[{i}]")
        out.append(item)
    return out


__all__ = ["FILENAME", "overlay_path", "parse_overlay", "load_overlay",
           "upsert_overlay", "remove_overlay"]
