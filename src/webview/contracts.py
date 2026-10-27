# -*- coding: utf-8 -*-
"""HTTP 边界契约：入参宽松校验与出参严格校验的形状声明。"""
from __future__ import annotations

from typing import Any, TypedDict

from ..core.types import ExportTarget
from ..typecheck import FreeDict


# =========================================================================== #
# HTTP 边界契约（TypedDict）
# =========================================================================== #
#
# 入参用 :func:`..typecheck.check_meta`（已知键宽容，未知键放行）；出参错误用
# :func:`..typecheck.check_out`（固定契约，严格）。章节响应为热路径，出口
# ``Chapter`` 校验仅在 typecheck 模式（trace / debug）开启，避免拖慢首屏。

class ExportRequest(TypedDict, total=False):
    """``POST /api/export`` 请求体的已知键。"""

    targets: list[ExportTarget]
    format: str
    options: FreeDict
    name: str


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


class FormatField(TypedDict, total=False):
    """``GET /api/formats`` 的 ``fields[]``：格式的一个**可设置选项**。

    ``key`` 来自模块 manifest 的 ``user_params``；其余键来自该模块
    ``params_schema.properties.<key>``（见 ``module.ParamProperty``）。
    """

    key: str                       # 选项键（= 模块 params 里的键名）
    type: str                      # string | integer | number | boolean ...
    enum: list[Any]                # 闭合取值集（UI 固定下拉）
    examples: list[Any]            # 建议值（可选可自定义，不是能力上限）
    default: Any                   # 缺省值
    description: str


class FormatView(TypedDict):
    """``GET /api/formats`` 的单条格式（出口契约）。

    ``pipeline`` 不是契约的一部分：它是配置内部结构，UI 需要的是能力视图
    （``fields`` / ``defaults``）；要看配置原文走
    ``get://config/exports$formats``。
    """

    name: str                      # ns:bare
    description: str
    fields: list[FormatField]
    defaults: FreeDict             # pipeline 各步 params 的合并值（键由模块决定）


# =========================================================================== #
# /debug 调试控制台（独立页面，不进主 SPA）
# =========================================================================== #

class DebugSessionRequest(TypedDict, total=False):
    """``POST /debug/api/session``：带上已有 id 时复用，否则新建。"""

    sessionId: str


class DebugExecRequest(TypedDict, total=False):
    """``POST /debug/api/exec``：一次 REPL 执行。"""

    sessionId: str
    code: str
    context: str                   # 缺省 = 会话当前上下文


class DebugContextRequest(TypedDict, total=False):
    """``POST /debug/api/contexts``：用明文 token 注册额外上下文。"""

    sessionId: str
    name: str
    token: str                     # 仅服务端保存，响应 / 日志都不回显
