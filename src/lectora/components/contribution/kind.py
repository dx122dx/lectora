# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""贡献 Kind 契约与中立的声明来源协议。

``ContributionKind`` 是某个贡献类别的完整契约；插件的 ``provides`` 只负责把
原始取值交给 Kind 解析，再由 Kind 展开成贡献。回调只依赖
:class:`ContributionSource`，不直接依赖插件根类型。
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional, Protocol

from lectora.components.config import ConfigError
from lectora.typecheck import FreeDict
from lectora.utils.identifier import Identifier
from lectora.utils.json_list import parse_json_list

from .contribution import Contribution, ContributionDecl

Provider = Literal["ref", "file"]

ParseFn = Callable[[Any, str], list[ContributionDecl]]
ExpandFn = Callable[[ContributionDecl, "ContributionSource", str],
                    list[Contribution]]
ItemsFn = Callable[[list[FreeDict], str, str], list[Contribution]]
ValidateFn = Callable[[Any, str], None]
ViewFn = Callable[[Any], Any]
PayloadValidateFn = Callable[[Any], None]


class ContributionSource(Protocol):
    """Kind 回调可用的中立来源能力（由插件层实现，不暴露 ``PluginRoot``）。"""

    def import_ref(self, ref: str, label: str, what: str) -> Any:
        """解析 ``pkg.mod:ATTR`` 引用并取属性。"""
        ...

    def read_text(self, rel: str) -> str:
        """读取相对来源根的文件文本。"""
        ...


def default_to_view(data: Any) -> Any:
    """载荷 → 对外视图：dataclass 转 dict，其余原样。"""
    if dataclasses.is_dataclass(data) and not isinstance(data, type):
        return dataclasses.asdict(data)
    return data


@dataclass(frozen=True)
class ContributionKind:
    """一个贡献类别的注册契约。

    ``from_items`` / ``validate_item`` 供文件型声明与本地覆盖层共用同一换算与
    校验口径；``to_view`` 负责把载荷转换成可序列化的视图形态。
    """

    id: Identifier
    singular: str
    parse: ParseFn
    expand: ExpandFn
    provider: Provider = "ref"
    unique: bool = False
    overlay_safe: bool = False
    from_items: Optional[ItemsFn] = None
    validate_item: Optional[ValidateFn] = None
    validate_payload: Optional[PayloadValidateFn] = None
    to_view: ViewFn = default_to_view


# --------------------------------------------------------------------------- #
# 通用声明解析 / 读取 helper（各领域 Kind 复用，不内置类别判断）
# --------------------------------------------------------------------------- #


def parse_ref_declarations(raw: Any, where: str) -> list[ContributionDecl]:
    """引用型声明：``{id: "pkg.mod:ATTR" | {ref, ...}}`` → 声明列表。"""
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} 必须是对象（标识 → 引用）：{raw!r}")
    out: list[ContributionDecl] = []
    for name, item in raw.items():
        ident = str(name)
        if isinstance(item, str):
            ref, extra = item.strip(), {}
        elif isinstance(item, dict):
            ref = str(item.get("ref") or "").strip()
            extra = {str(k): v for k, v in item.items() if k != "ref"}
        else:
            raise ConfigError(
                f"{where}.{ident} 应为引用字符串或对象：{item!r}")
        if ":" not in ref:
            raise ConfigError(
                f"{where}.{ident} 应为 'pkg.mod:ATTR' 格式，得到 {ref!r}")
        out.append(ContributionDecl(
            id=ident, ref=ref,
            name=str(extra.get("name") or "").strip(),
            description=str(extra.get("description") or ""),
            extra=extra))
    return out


def parse_file_declarations(raw: Any, where: str) -> list[ContributionDecl]:
    """文件型声明：``[rel, ...]`` → 声明列表（拒绝绝对路径与 ``..``）。"""
    if not isinstance(raw, list):
        raise ConfigError(f"{where} 必须是数组（文件相对路径）：{raw!r}")
    out: list[ContributionDecl] = []
    for item in raw:
        rel = str(item or "").strip()
        if not rel:
            continue
        rel = rel.replace("\\", "/")
        if ".." in rel or rel.startswith("/"):
            raise ConfigError(f"{where} 不允许包含 .. 或绝对路径：{rel!r}")
        out.append(ContributionDecl(rel=rel))
    return out


def read_json_list(source: ContributionSource, rel: str, *, what: str,
                   list_fields: tuple[str, ...] = ()) -> list[FreeDict]:
    """经中立来源读 JSON 列表（错误信息带类别名，便于定位）。"""
    try:
        text = source.read_text(rel)
    except (OSError, ValueError, KeyError) as e:
        raise RuntimeError(f"读取 {what} 文件 {rel} 失败：{e}") from e
    return parse_json_list(rel, text, list_fields=list_fields)


__all__ = [
    "Provider", "ContributionSource", "ContributionKind",
    "default_to_view", "parse_ref_declarations", "parse_file_declarations",
    "read_json_list",
]
