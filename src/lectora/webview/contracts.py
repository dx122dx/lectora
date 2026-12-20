# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""HTTP 边界契约：入参宽松校验与出参严格校验的形状声明。"""
from __future__ import annotations

from typing import TypedDict

from lectora.typecheck import FreeDict


# =========================================================================== #
# HTTP 边界契约（TypedDict）
# =========================================================================== #
#
# 入参用 :func:`..typecheck.check_meta`（已知键宽容，未知键放行）；出参错误用
# :func:`..typecheck.check_out`（固定契约，严格）。章节响应为热路径，出口
# ``Chapter`` 校验仅在 typecheck 模式（trace / debug）开启，避免拖慢首屏。

class TaskSchemaRequest(TypedDict, total=False):
    """``POST /api/task-types/schema`` 请求体。"""

    type: str
    params: FreeDict


class TaskCreateRequest(TypedDict, total=False):
    """``POST /api/tasks`` 请求体。"""

    type: str
    params: FreeDict


class TaskActionRequest(TypedDict, total=False):
    """``POST /api/tasks/cancel|delete`` 请求体。"""

    kind: str
    key: str


class AuthRequest(TypedDict, total=False):
    """``POST /api/auth/request`` 请求体的已知键。"""

    groups: list[str]
    code: str          # 6 位人工核对码（浏览器显示 / 终端手敲）
    client_id: str     # 询问分组键（前端每次页面加载生成；非授权因子）


class AuthMenuEntry(TypedDict):
    """``GET /api/auth/permissions`` 的 ``groups[]``：一个可申请的权限组。"""

    id: str
    label: str
    permission: list[str]
    type: str          # required | default | optional
