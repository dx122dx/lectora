# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""URI 语法 / 分派 / 内容解析。

    <runner>://<origin_type>/<path>[?<query>]

- runner      ∈ get / read / open / json / url-bases / library
- origin_type ∈ assets / content / external / config / task / security
- path        由 origin_type 解析；query 原样交 runner

分层职责（谁碰什么）：

    Parser    只做语法切分：runner / origin_type / path / query
    origin    把 path 翻译成**内容**（Path / value / Chapter / JsonFile / str）
    Security  唯一鉴权点（``SecurityManager.check``）
    Runner    只判断"收到的内容是否合法"，产出 ``Response``
    handler   只做 ``Response`` ↔ HTTP 的翻译

origin 产出什么**不由 Runner 意志转移**；Runner 不认识 origin-type / path。
"""
from __future__ import annotations

import threading
import urllib.parse
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Optional

from lectora.typecheck import FreeDict
from lectora.core.session import SessionBound
from lectora.utils.console import get_logger
from .origin import Origin, OriginRegistry, OriginRequest
from .origins import AssetRef, parse_resource

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from lectora.components.security import TokenLike

from .types import (ERROR_CODE_INTERNAL, ERROR_CODE_MALFORMED,
                    ERROR_CODE_NOT_FOUND, ERROR_CODE_UNAUTHORIZED,
                    ERROR_CODE_UNSUPPORTED, ORIGIN_ORIGIN, ORIGIN_PARSER,
                    ORIGIN_RUNNER, ORIGIN_SECURITY, ErrorInfo, ResourceError)

# =========================================================================== #
# ParsedURI / Response
# =========================================================================== #

@dataclass(frozen=True)
class ParsedURI:
    raw: str = ""
    runner: str = ""                    # get / read / open / json / ...
    origin_type: str = ""               # assets / content / external / ...
    path: str = ""                      # 未做语义解析的 path
    content: Any = None                 # origin 产出的内容（鉴权后才填充）
    query_str: str = ""
    query: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str]:
        return (self.runner, self.origin_type)

    def is_legal(self, origins: Optional[Any] = None) -> bool:
        """runner + origin_type 齐备；给定注册表时还要求 origin 已注册。"""
        if not (self.runner and self.origin_type):
            return False
        return origins is None or self.origin_type in origins


_log = get_logger("resource.uri")


@dataclass
class Response:
    """Runner 返回。

    ``kind`` 描述 ``data`` 的实际类型：

        "bytes"    data: bytes
        "url"      data: str（一个 URL）
        "urls"     data: list[str]（候选 URL 列表）
        "json"     data: JsonFile（dot-accessor）
        "open"     data: file handle（文件类内容统一形态；``f.name`` 是绝对路径）
        "content"  data: dict（Chapter / Library.get_md 结果）
        "value"    data: Any（JSON 字段值 / 视图结果）
        "stream"   data: ChildrenStream / SearchStream（惰性条目流：total + 迭代器）
        "error"    data: ErrorInfo（code / message / origin / extra）

    ``uri`` 由 Registry 补全（Runner 可留空）。

    失败构造**唯一入口**是 ``Response.fail()``：错误细节只存在于
    ``data: ErrorInfo``（``resp.data["message"]`` / ``resp.data["code"]``）。
    """
    kind: str = "error"
    uri: Optional[ParsedURI] = None
    data: Any = None

    @classmethod
    def fail(cls, code: str, message: str, *, origin: str = "",
             extra: Optional[FreeDict] = None,
             uri: Optional[ParsedURI] = None) -> "Response":
        """构造失败响应（唯一入口；禁止再手写 ``kind="error"``）。"""
        info: ErrorInfo = {
            "code": code,
            "message": str(message),
            "origin": origin,
            "extra": dict(extra or {}),
        }
        return cls(kind="error", uri=uri, data=info)

    @property
    def ok(self) -> bool:
        return self.kind != "error"


# =========================================================================== #
# Parser（纯语法，不碰资源）
# =========================================================================== #

def _parse_query(qs: str) -> dict[str, str]:
    if not qs:
        return {}
    return dict(urllib.parse.parse_qsl(qs, keep_blank_values=True))


class Parser:

    @staticmethod
    def parse(uri: str) -> ParsedURI:
        raw = uri or ""
        if not raw:
            return ParsedURI(raw="")

        parts = urllib.parse.urlsplit(raw)
        runner = (parts.scheme or "").lower()
        origin_type = (parts.netloc or "").lower()
        path = parts.path or ""
        qs = parts.query or ""

        return ParsedURI(
            raw=uri, runner=runner, origin_type=origin_type,
            path=path, content=None,
            query_str=qs, query=_parse_query(qs),
        )


# =========================================================================== #
# Registry
# =========================================================================== #

class UriRegistry(SessionBound):
    """(runner, origin_type) → runner impl。

    键是两段自由字符串而不是 ``Identifier``，且运行期可注册 / 注销（热替换），
    因此不并入 :class:`~lectora.utils.registry_domain.RegistryDomain`。

    鉴权点需要会话环境的安全域，由注册器在登记 value 时绑定。
    """

    def __init__(self, origins: Optional[OriginRegistry] = None) -> None:
        self.origins: OriginRegistry = origins or OriginRegistry()
        self._runners: dict[tuple[str, str], Any] = {}
        self._owners: dict[tuple[str, str], str] = {}
        self._lock: threading.Lock = threading.Lock()

    def register(self, runner: str, origin_type: str, impl: Any, *,
                 owner: str = "", replace: bool = True) -> bool:
        """登记 runner × origin 组合；返回是否新增。

        ``replace=False`` 时禁止覆盖：同归属同对象算幂等，否则报错。
        """
        key = (runner.lower(), origin_type.lower())
        with self._lock:
            existing = self._runners.get(key)
            if existing is not None and not replace:
                if owner and self._owners.get(key) == owner and existing is impl:
                    return False
                raise ValueError(f"runner 组合已注册：{key[0]}://{key[1]}")
            self._runners[key] = impl
            self._owners[key] = owner
            return existing is None

    def unregister(self, runner: str, origin_type: str, *,
                   owner: str = "") -> bool:
        key = (runner.lower(), origin_type.lower())
        with self._lock:
            if key not in self._runners:
                return False
            if owner and self._owners.get(key) != owner:
                return False
            self._runners.pop(key, None)
            self._owners.pop(key, None)
            return True

    def register_origin(self, name: str, origin: Origin, *,
                        owner: str = "", replace: bool = False) -> bool:
        return self.origins.register(name, origin, owner=owner, replace=replace)

    def unregister_origin(self, name: str, *, owner: str = "") -> bool:
        return self.origins.unregister(name, owner=owner)

    def has(self, runner: str, origin_type: str) -> bool:
        key = (runner.lower(), origin_type.lower())
        with self._lock:
            return key in self._runners

    def get(self, runner: str, origin_type: str) -> Any:
        key = (runner.lower(), origin_type.lower())
        with self._lock:
            return self._runners.get(key)

    def keys(self) -> list[tuple[str, str]]:
        with self._lock:
            return sorted(self._runners.keys())

    def clear(self) -> None:
        with self._lock:
            self._runners.clear()
            self._owners.clear()

    # ---- 分派 ---- #

    def resolve(self, uri: str, *, token: "TokenLike | None" = None,
                **params: Any) -> Response:
        """语法解析 → origin 规范化 → 鉴权 → origin 产出内容 → runner 分派。

        - ``token``：本次调用的调用者凭证（调用链级）；``None`` 判为未认证。
        - 默认权限检查在规范化 URI 上执行；通过后还要过 origin 的额外鉴权，
          后者只能拒绝，抛异常或返回非法值均按拒绝处理。
        - 未通过默认鉴权时不调用额外鉴权、不解析内容。失败一律经
          ``Response.fail`` 构造。
        """
        try:
            parsed = Parser.parse(uri)
        except Exception as e:
            return Response.fail(
                ERROR_CODE_MALFORMED,
                f"URI 解析失败：{type(e).__name__}: {e}",
                origin=ORIGIN_PARSER)

        if not parsed.runner or not parsed.origin_type:
            return Response.fail(
                ERROR_CODE_MALFORMED, f"URI 缺少 runner/origin：{uri!r}",
                origin=ORIGIN_PARSER, uri=parsed)

        # ---- 默认鉴权（唯一入口） ----
        from lectora.components.security.component import SecurityComponent

        caller = token                    # TokenLike | None（边界已归一，无裸 str）
        origin = self.origins.get(parsed.origin_type)
        if origin is None:
            # 未知 origin 也先过默认鉴权，避免向未授权调用透露 origin 是否存在
            denial = self.session.get[SecurityComponent]().check(caller, uri)
            if denial is not None:
                return Response.fail(
                    denial.code, denial.message,
                    origin=ORIGIN_SECURITY, uri=parsed)
            return Response.fail(
                ERROR_CODE_UNSUPPORTED, f"未知 origin_type：{parsed.origin_type}",
                origin=ORIGIN_ORIGIN, uri=parsed)

        # ---- origin 路径规范化（纯函数，必须在鉴权之前） ----
        try:
            canonical_input = (parsed.path if origin.raw_path
                               else urllib.parse.unquote(parsed.path))
            canonical_path = origin.canonicalize(canonical_input)
        except ResourceError as e:
            return Response.fail(
                e.code, str(e), origin=ORIGIN_ORIGIN, extra=e.extra, uri=parsed)
        except ValueError as e:
            return Response.fail(
                ERROR_CODE_MALFORMED, str(e), origin=ORIGIN_ORIGIN, uri=parsed)
        except Exception as e:
            return Response.fail(
                ERROR_CODE_INTERNAL,
                f"origin 规范化失败：{type(e).__name__}: {e}",
                origin=ORIGIN_ORIGIN, uri=parsed)
        if (not isinstance(canonical_path, str)
                or any(ch in canonical_path for ch in "?#")
                or any(ord(ch) < 0x20 or ord(ch) == 0x7f
                       for ch in canonical_path)
                or (canonical_path and not canonical_path.startswith("/"))):
            return Response.fail(
                ERROR_CODE_MALFORMED,
                f"origin 返回了非法规范路径：{canonical_path!r}",
                origin=ORIGIN_ORIGIN, uri=parsed)
        if (not origin.raw_path
                and urllib.parse.unquote(canonical_path) != canonical_path):
            return Response.fail(
                ERROR_CODE_MALFORMED,
                f"origin 规范路径仍含百分号编码：{canonical_path!r}",
                origin=ORIGIN_ORIGIN, uri=parsed)
        canonical_uri = urllib.parse.urlunsplit((
            parsed.runner, parsed.origin_type, canonical_path,
            parsed.query_str, ""))
        canonical = replace(parsed, raw=canonical_uri, path=canonical_path)

        denial = self.session.get[SecurityComponent]().check(caller, canonical_uri)
        if denial is not None:
            return Response.fail(
                denial.code, denial.message,
                origin=ORIGIN_SECURITY, uri=canonical)

        merged = {**parsed.query, **params}

        # ---- origin 额外鉴权（默认通过后才调用；只能拒绝） ----
        request = OriginRequest(
            uri=canonical_uri, runner=canonical.runner,
            origin_type=canonical.origin_type, path=canonical_path,
            query=merged, token=caller)
        try:
            reason = origin.authorize(request)
        except Exception as e:
            _log.warning("额外鉴权异常 %s：%s: %s",
                         canonical_uri, type(e).__name__, e)
            return Response.fail(
                ERROR_CODE_UNAUTHORIZED, "额外鉴权失败",
                origin=ORIGIN_SECURITY, uri=canonical)
        if reason is not None:
            msg = (reason.strip() if isinstance(reason, str)
                   else "")
            return Response.fail(
                ERROR_CODE_UNAUTHORIZED, msg or "额外鉴权未通过",
                origin=ORIGIN_SECURITY, uri=canonical)

        # ---- runner 分派（非法组合在注册期就不存在） ----
        runner = self._runners.get(canonical.key)
        if runner is None:
            return Response.fail(
                ERROR_CODE_UNSUPPORTED,
                f"不支持 {canonical.runner}:// on {canonical.origin_type}",
                origin=ORIGIN_RUNNER, uri=canonical)

        # ---- origin 产出内容（鉴权之后才解析 path） ----
        try:
            content = origin.resolve(canonical_path, merged, caller)
        except ResourceError as e:
            return Response.fail(
                e.code, str(e), origin=ORIGIN_ORIGIN,
                extra=e.extra, uri=canonical)
        except ValueError as e:
            # 裸 ValueError 没有语义码，按 not_found 归类
            return Response.fail(
                ERROR_CODE_NOT_FOUND, str(e),
                origin=ORIGIN_ORIGIN, uri=canonical)
        except Exception as e:
            return Response.fail(
                ERROR_CODE_INTERNAL,
                f"资源解析失败：{type(e).__name__}: {e}",
                origin=ORIGIN_ORIGIN, uri=canonical)

        parsed = replace(canonical, content=content)
        try:
            resp = runner.run(content, merged, caller)
        except Exception as e:
            return Response.fail(
                ERROR_CODE_INTERNAL,
                f"Runner 异常：{type(e).__name__}: {e}",
                origin=ORIGIN_RUNNER, uri=parsed)

        if not isinstance(resp, Response):
            return Response.fail(
                ERROR_CODE_INTERNAL,
                f"Runner 返回类型非法：{type(resp).__name__}",
            )
        if resp.uri is None:
            resp.uri = parsed
        return resp


__all__ = [
    "AssetRef", "parse_resource", "ParsedURI", "Response", "Parser",
    "UriRegistry",
]
