# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""资源「内容」的类型标注与错误码契约（类型零开销；错误码常量运行时可用）。"""
from __future__ import annotations

from typing import Any, Optional, Required, TypedDict

from lectora.typecheck import FreeDict

# =========================================================================== #
# 错误码契约：code 表语义，origin 表产生层（两者正交）
# =========================================================================== #

# code：出了什么事（机器可读，HTTP 状态码翻译的唯一依据）
ERROR_CODE_UNAUTHORIZED = "unauthorized"        # token 无权访问该 URI
ERROR_CODE_UNAUTHENTICATED = "unauthenticated"  # 未携带 / 无法识别 token
ERROR_CODE_NOT_FOUND = "not_found"              # 文件 / 字段 / 章节 / 任务不存在
ERROR_CODE_MALFORMED = "malformed"              # path / 参数 / 内容形态非法
ERROR_CODE_UNSUPPORTED = "unsupported"          # 未知的 runner / origin / 操作
ERROR_CODE_INTERNAL = "internal"                # 环境缺失 / IO 异常等内部错误
ERROR_CODE_BUSY = "busy"                        # 资源忙（预留）

# origin：错误产生在哪一层
ORIGIN_SECURITY = "security"                    # SecurityManager.check
ORIGIN_PARSER = "parser"                        # Parser / 语法层
ORIGIN_ORIGIN = "origin"                        # origin 解析（含 ResourceError）
ORIGIN_RUNNER = "runner"                        # Runner
ORIGIN_ASSET = "asset"                          # AssetStore


class ErrorInfo(TypedDict):
    """失败 Response 的 ``data`` 形态（成功 Response 仍是各 kind 原有负载）。

    - ``code``    语义码（上表常量），供机器判定；
    - ``message`` 面向人的可读文案；
    - ``origin``  产生层常量（上表）；
    - ``extra``   结构化补充（违反的前缀、异常类型名等）。
    """
    code: str
    message: str
    origin: str
    # 开放形态：结构化补充的键由产生层决定，见 ERROR_CODE_* 的使用处
    extra: dict[str, Any]


class ResourceError(ValueError):
    """origin 层抛出的**带语义码**的错误。

    兼容 ``ValueError``（既有 ``except ValueError`` 的调用方不受影响）；
    ``UriRegistry.resolve`` 捕获后翻成携带 ``code`` 的 error Response。
    不带码的裸 ``ValueError`` 会被归为 ``not_found``。
    """

    def __init__(self, message: str, *,
                 code: str = ERROR_CODE_NOT_FOUND,
                 extra: Optional[FreeDict] = None) -> None:
        super().__init__(message)
        self.code: str = code
        self.extra: Optional[dict[str, Any]] = extra


class Chapter(TypedDict, total=False):
    """content origin 产出的内容：即 ``Library.get_md()`` 返回的 dict。

    目录与章节**同类型**（用 ``is_dir`` 区分）：Runner 凭 query 决定是取
    正文还是列举子节点，而不是靠 path 形态猜。
    """
    path: str
    name: str
    title: str
    # 开放形态：章节 front matter，已知键见 FrontMatter，未知键保留
    meta: dict[str, Any]
    body: str
    chain: list[dict[str, Any]]
    text: str
    html: str
    is_dir: bool


class Url(str):
    """origin 明确表示"这是一个 URL"的字符串内容。

    Runner 靠它区分「URL」与「恰好是字符串的字段值」：两者都是 ``str``，
    语义却不同 —— 由 origin 决定产出哪个，Runner 只认类型。
    """
    __slots__ = ()


class ExportTarget(TypedDict, total=False):
    """导出目标（来自内容选择器 / pipeline 产出）。

    ``task/create/export`` 的入参契约：已知键在这里，未知键保留（调用方
    ``check_meta`` 做宽容校验）。``path`` / ``kind`` 是每个目标的必备键，
    其余键按来源可选。
    """
    path: Required[str]             # 相对库根的内容路径
    kind: Required[str]             # "dir" | "md"
    title: str
    rel: str


class CollectedItem(TypedDict):
    """``Library.collect`` 的产出：展开后的真实章节路径 + 来源目标。"""
    path: str                       # 相对库根的内容路径
    src_target: Optional[str]       # 命中自哪个目录目标；显式指定的章节为 None


__all__ = [
    # 错误码契约
    "ERROR_CODE_UNAUTHORIZED", "ERROR_CODE_UNAUTHENTICATED",
    "ERROR_CODE_NOT_FOUND", "ERROR_CODE_MALFORMED",
    "ERROR_CODE_UNSUPPORTED", "ERROR_CODE_INTERNAL", "ERROR_CODE_BUSY",
    "ORIGIN_SECURITY", "ORIGIN_PARSER", "ORIGIN_ORIGIN",
    "ORIGIN_RUNNER", "ORIGIN_ASSET",
    "ErrorInfo", "ResourceError",
    # 内容类型
    "Chapter", "Url",
    # 导出任务入参 / 产出
    "ExportTarget", "CollectedItem",
]
