# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""与领域无关的 HTTP 工具：状态码翻译、query 取值、cookie 读写、JSON 兜底。"""
from __future__ import annotations

from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler
from typing import Any, Optional, Protocol, Sequence, cast

from lectora.components.resource.types import (ERROR_CODE_BUSY, ERROR_CODE_INTERNAL,
                              ERROR_CODE_MALFORMED, ERROR_CODE_UNAUTHENTICATED,
                              ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNSUPPORTED)
from lectora.typecheck import FreeDict

# 浏览器会话 token 的 cookie 名
_COOKIE_NAME = "lgqm_token"

# 客户端中途断开（刷新 / 关页面 / 取消图片加载）：不是服务端故障，
# 只记 debug，不打 ERROR 堆栈。
_CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


class _HasData(Protocol):
    """``_err_info`` 只读 ``data``：测试替身不必是完整 ``Response``。"""

    data: Any


def _as_dict(value: Any) -> FreeDict:
    """外部 JSON 的对象侧收窄：非对象 → 空对象。

    ``data`` / ``json.loads`` 的值是 ``Any``；直接 ``isinstance(value, dict)``
    会被推成 ``dict[Unknown, Unknown]``，未知类型随字段读取一路扩散到调用方。
    """
    return cast(FreeDict, value) if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    """外部 JSON 的数组侧收窄：非数组 → 空数组。"""
    return cast(list[Any], value) if isinstance(value, list) else []


def _as_dicts(value: Any) -> list[FreeDict]:
    """外部 JSON 数组里的对象项（非对象项丢弃）。"""
    return [cast(FreeDict, x) for x in _as_list(value) if isinstance(x, dict)]


def _err_info(resp: _HasData) -> tuple[str, str]:
    """失败 Response 的 ``(code, message)``（data 非 dict 时安全兜底）。"""
    info = _as_dict(resp.data)
    return str(info.get("code") or ""), str(info.get("message") or "")


def _is_auth_error(code: str) -> bool:
    """``code`` 是否属于鉴权失败（未携带 / 未识别 / 未授权）。"""
    return code in (ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNAUTHENTICATED)


def _http_status(code: str, default: int = 404) -> int:
    """语义码 → HTTP 状态码：按 ``resp.data["code"]`` 翻译，不看文案。"""
    if _is_auth_error(code):
        return 401
    if code in (ERROR_CODE_MALFORMED, ERROR_CODE_UNSUPPORTED):
        return 400
    if code in (ERROR_CODE_INTERNAL, ERROR_CODE_BUSY):
        return 500
    return default


def _qint(qs: dict[str, list[str]], key: str, default: int, *,
          lo: int = 0, hi: int = 10_000) -> int:
    """取整型 query 参数；脏值回落 ``default``，不抛穿 handler。"""
    raw = (qs.get(key) or [""])[0]
    try:
        n = int(str(raw or default))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _is_svg(name: str, ctype: str) -> bool:
    """是否 SVG 内容（SVG 一律转附件下载）。"""
    return str(name or "").lower().endswith(".svg") or str(
        ctype or "").startswith("image/svg+xml")


def _read_cookie(handler: BaseHTTPRequestHandler, name: str) -> str:
    """从请求头的 Cookie 里取指定 key 的值；没有 → ""。

    交给 ``http.cookies.SimpleCookie``：quoted-string / 转义 / 同名重复都
    由标准库处理。
    """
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
    """构造 ``Set-Cookie`` 头（值经 SimpleCookie 转义：token 含 ``/`` 会加引号）。

    ``ttl`` 秒 → ``Max-Age``；``None`` = 会话级 cookie。
    """
    jar = SimpleCookie()
    jar[_COOKIE_NAME] = value
    morsel = jar[_COOKIE_NAME]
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
