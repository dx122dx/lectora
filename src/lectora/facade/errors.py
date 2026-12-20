# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Facade 的失败契约：唯一异常族 + 按语义码分类。

稳定契约只有两条：**失败一律抛 ``FacadeError`` 子类**、**异常携带原始
``Response``**。分类只按 ``Response.data["code"]`` 决定，不引入第二套判定 ——
上层要翻译 HTTP 状态码 / CLI 退出码，或排查"这条 URI 为什么失败"，直接读
``error.response``，不必反推 Facade 做了什么。
"""
from __future__ import annotations

from typing import Any, cast

from lectora.components.resource.types import (ERROR_CODE_BUSY, ERROR_CODE_INTERNAL,
                              ERROR_CODE_MALFORMED, ERROR_CODE_NOT_FOUND,
                              ERROR_CODE_UNAUTHENTICATED,
                              ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNSUPPORTED,
                              ORIGIN_ORIGIN, ErrorInfo)
from lectora.components.resource.uri import Response
from lectora.typecheck import FreeDict

#: Facade 自身校验失败的 origin 标签（与 resource 层的 origin 词表并列）。
ORIGIN_FACADE = "facade"


class FacadeError(Exception):
    """公开 API 的唯一失败形态。

    ``response`` 是原始失败响应（含 ``uri`` 与 ``ErrorInfo``）：翻译错误码、
    记录日志、排查 URI 都读它。
    """

    def __init__(self, response: Response) -> None:
        self.response: Response = response
        info = cast(ErrorInfo, response.data)
        self.code: str = str(info["code"] or ERROR_CODE_INTERNAL)
        self.message: str = str(info["message"] or "")
        self.origin: str = str(info["origin"] or "")
        self.extra: FreeDict = info["extra"]
        self.uri: str = str(getattr(response.uri, "raw", "") or "")
        super().__init__(self._describe())

    def _describe(self) -> str:
        head = f"{self.code}：{self.message}" if self.message else self.code
        return f"{head}（{self.uri}）" if self.uri else head

    @classmethod
    def from_response(cls, response: Response) -> "FacadeError":
        """按 ``code`` 选子类；未知码回落基类（不隐藏错误）。"""
        info = cast(ErrorInfo, response.data)
        kind = _BY_CODE.get(str(info["code"] or ""))
        return (kind or cls)(response)

    @classmethod
    def local(cls, code: str, message: str) -> "FacadeError":
        """Facade 侧校验失败（尚未走到 URI）同样用本异常族。"""
        return cls.from_response(Response.fail(
            code, message, origin=ORIGIN_FACADE))


class FacadeUnauthenticated(FacadeError):
    """未携带 token，或 token 无法识别 / 已过期。"""


class FacadeUnauthorized(FacadeError):
    """token 有效，但未被授权访问该 URI。"""


class FacadeNotFound(FacadeError):
    """目标不存在（文件 / 章节 / 任务 / 字段 / token / 登记项）。"""


class FacadeMalformed(FacadeError):
    """参数或路径形态非法。"""


class FacadeUnsupported(FacadeError):
    """不支持的 runner / origin / 操作。"""


class FacadeInternal(FacadeError):
    """环境缺失、IO 异常等内部错误。"""


class FacadeBusy(FacadeError):
    """资源忙（保留码，当前未使用）。"""


_BY_CODE: dict[str, type[FacadeError]] = {
    ERROR_CODE_UNAUTHENTICATED: FacadeUnauthenticated,
    ERROR_CODE_UNAUTHORIZED: FacadeUnauthorized,
    ERROR_CODE_NOT_FOUND: FacadeNotFound,
    ERROR_CODE_MALFORMED: FacadeMalformed,
    ERROR_CODE_UNSUPPORTED: FacadeUnsupported,
    ERROR_CODE_INTERNAL: FacadeInternal,
    ERROR_CODE_BUSY: FacadeBusy,
}


def unwrap(response: Response) -> Any:
    """成功返 ``data``，失败抛 ``FacadeError`` 子类（唯一转换点）。"""
    if not response.ok:
        raise FacadeError.from_response(response)
    return response.data


__all__ = [
    "ORIGIN_FACADE",
    "FacadeError", "FacadeUnauthenticated", "FacadeUnauthorized",
    "FacadeNotFound", "FacadeMalformed", "FacadeUnsupported",
    "FacadeInternal", "FacadeBusy",
    "unwrap",
]
