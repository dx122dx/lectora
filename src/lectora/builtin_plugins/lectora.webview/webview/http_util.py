# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""与领域无关的 HTTP 工具：状态码翻译、cookie、JSON 兜底。"""
from __future__ import annotations

from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler
from typing import Any, Optional, Sequence, cast

from lectora.components.resource.types import (
    ERROR_CODE_BUSY, ERROR_CODE_INTERNAL, ERROR_CODE_MALFORMED,
    ERROR_CODE_UNAUTHENTICATED, ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNSUPPORTED)
from lectora.typecheck import FreeDict

COOKIE_NAME = "lgqm_token"
CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


def _as_dict(value: Any) -> FreeDict:
    return cast(FreeDict, value) if isinstance(value, dict) else {}


def _as_dicts(value: Any) -> list[FreeDict]:
    if not isinstance(value, list):
        return []
    return [cast(FreeDict, x) for x in value if isinstance(x, dict)]


def _err_info(resp: Any) -> tuple[str, str]:
    info = _as_dict(getattr(resp, "data", None))
    return str(info.get("code") or ""), str(info.get("message") or "")


def _http_status(code: str, default: int = 404) -> int:
    if code in (ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNAUTHENTICATED):
        return 401
    if code in (ERROR_CODE_MALFORMED, ERROR_CODE_UNSUPPORTED):
        return 400
    if code in (ERROR_CODE_INTERNAL, ERROR_CODE_BUSY):
        return 500
    return default


def _is_svg(name: str, ctype: str) -> bool:
    return str(name or "").lower().endswith(".svg") or str(
        ctype or "").startswith("image/svg+xml")


def _read_cookie(handler: BaseHTTPRequestHandler, name: str) -> str:
    raw = handler.headers.get("Cookie") or ""
    if not raw:
        return ""
    jar = SimpleCookie()
    try:
        jar.load(raw)
    except CookieError:
        return ""
    morsel = jar.get(name)
    return morsel.value if morsel is not None else ""


def _set_cookie_header(value: str, ttl: Optional[float] = None) -> str:
    jar = SimpleCookie()
    jar[COOKIE_NAME] = value
    morsel = jar[COOKIE_NAME]
    morsel["path"] = "/"
    morsel["httponly"] = True
    morsel["samesite"] = "Lax"
    if ttl is not None:
        morsel["max-age"] = str(int(ttl))
    return morsel.OutputString()


def _json_safe(obj: Any) -> Any:
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in _as_dict(obj).items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(x) for x in cast(Sequence[object], obj)]
    return str(obj)


__all__ = [
    "CLIENT_GONE", "COOKIE_NAME", "_as_dict", "_as_dicts", "_err_info",
    "_http_status", "_is_svg", "_json_safe", "_read_cookie",
    "_set_cookie_header",
]
