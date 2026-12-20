# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""CLI 的统一错误出口：打印 + 退出码映射。

命令层不再各自 ``err_console.print`` + ``sys.exit``；这样退出码与文案只有
一处口径。URI 失败用 :func:`fail_from_response` 按语义码映射。
"""
from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any, NoReturn

from rich.text import Text

if TYPE_CHECKING:
    from lectora.components.resource.uri import Response

from lectora.utils.console import err_console
from lectora.components.resource.types import (ERROR_CODE_BUSY, ERROR_CODE_INTERNAL,
                              ERROR_CODE_MALFORMED, ERROR_CODE_NOT_FOUND,
                              ERROR_CODE_UNAUTHENTICATED,
                              ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNSUPPORTED)
from .exit import Exit

_URI_CODES: dict[str, Exit] = {
    ERROR_CODE_NOT_FOUND: Exit.NOT_FOUND,
    ERROR_CODE_UNAUTHORIZED: Exit.DENIED,
    ERROR_CODE_UNAUTHENTICATED: Exit.DENIED,
    ERROR_CODE_MALFORMED: Exit.USAGE,
    ERROR_CODE_UNSUPPORTED: Exit.USAGE,
    ERROR_CODE_INTERNAL: Exit.FAIL,
    ERROR_CODE_BUSY: Exit.FAIL,
}


def fail(code: Exit | int, message: str, *,
         detail: str = "") -> NoReturn:
    """打印红色错误并退出；``detail`` 作为 dim 第二行。"""
    err_console.print(Text(str(message), style="red"))
    if detail:
        err_console.print(Text(str(detail), style="dim"))
    sys.exit(int(code))


def fail_from_response(resp: Any, *, what: str = "操作失败") -> NoReturn:
    """把 ``Response(kind="error")`` 翻成退出码 + 红色错误。"""
    data = getattr(resp, "data", None)
    info = data if isinstance(data, dict) else {}
    code = str(info.get("code") or "")
    message = str(info.get("message") or code or "未知错误")
    fail(_URI_CODES.get(code, Exit.FAIL), f"{what}：{message}")


def fail_from_facade(exc: Any, *, what: str = "操作失败") -> NoReturn:
    """把 ``FacadeError`` 翻成退出码 + 红色错误（与上面同一份码表）。"""
    code = str(getattr(exc, "code", "") or "")
    message = str(getattr(exc, "message", "") or code or "未知错误")
    fail(_URI_CODES.get(code, Exit.FAIL), f"{what}：{message}")


def exit_for_code(code: str) -> Exit:
    """URI 语义码 → 退出码。"""
    return _URI_CODES.get(str(code or ""), Exit.FAIL)


def response_code(resp: "Response") -> Exit:
    """只取 URI 失败对应的退出码（需要自行处理文案时用）。"""
    info = resp.data if isinstance(resp.data, dict) else {}
    return exit_for_code(str(info.get("code") or ""))


__all__ = ["fail", "fail_from_response", "fail_from_facade",
           "exit_for_code", "response_code"]
