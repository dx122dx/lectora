# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""应用配置相关的外部 JSON 文档契约（TypedDict）。

数据源与导出格式的文档契约在 :mod:`lectora.components.catalog.contracts`。
这些文档可能携带未知键（plugin 扩展、未来字段），因此**不**用 trycast
（拒绝未知键），而用 :func:`lectora.typecheck.check_meta` 做「已知键宽容」
校验。字段仍存 ``dict[str, Any]`` / ``list[dict]``，契约只作文档 + 已知键校验。
"""
from __future__ import annotations

from typing import Any, NotRequired, TypedDict

from lectora.typecheck import FreeDict


class AuthGroupSpec(TypedDict):
    """单个权限组（``server.auth.groups.<组名>``）的已知键契约。

    ``permission`` 是 gitignore 风格**通配符**模式列表（不是"前缀"）：
    ``*`` 不跨 ``/``、``**`` 跨、``?`` 单字符；普通路径按目录语义命中其后代。
    """
    label: str
    permission: list[str]
    type: str


class PipelineStepDef(TypedDict, total=False):
    """pipeline 单步（归一化后的形态：``{"module", "params"}``）。"""
    module: str
    params: FreeDict


# pipeline 单步的**原始形态**（归一化前）：模块名字符串，或任意 dict 步骤。
# 边界校验发生在 ``normalize_pipeline`` 之前，故契约只要求「list[str | dict]」，
# 真正的结构校验由归一化逻辑负责（非法步会抛 ConfigError）。
PipelineStepRaw = str | dict[str, Any]


__all__ = [
    "AuthGroupSpec", "PipelineStepDef", "PipelineStepRaw",
]
