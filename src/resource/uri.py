# -*- coding: utf-8 -*-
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

from .origins import (ORIGIN_RESOLVERS, AssetRef, parse_resource,
                      register_origin)

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from ..security import TokenLike
from .types import (ERROR_CODE_INTERNAL, ERROR_CODE_MALFORMED,
                    ERROR_CODE_NOT_FOUND, ERROR_CODE_UNAUTHORIZED,
                    ERROR_CODE_UNSUPPORTED, ORIGIN_ORIGIN, ORIGIN_PARSER,
                    ORIGIN_RUNNER, ORIGIN_SECURITY, ErrorInfo, ResourceError)

# =========================================================================== #
# 链接分类（唯一真相）
# =========================================================================== #

# 锚点 / 页面内跳转 / 浏览器特殊协议（非 URL，不参与 SSRF 判定）
_ANCHOR_PREFIXES = ("#", "mailto:", "javascript:", "tel:", "data:")


def is_anchor(href: str) -> bool:
    """锚点 / 浏览器特殊协议（``#`` / ``mailto:`` / ``data:`` / ...）。"""
    return bool(href) and href.startswith(_ANCHOR_PREFIXES)


def is_external(href: str) -> bool:
    """可交给浏览器打开的 URL（``http://`` / ``https://`` / ``//``）。"""
    low = (href or "").lower()
    return low.startswith(("http://", "https://", "//"))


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

    def is_legal(self) -> bool:
        """runner + origin_type 齐备且 origin 已注册即合法。"""
        return (bool(self.runner)
                and self.origin_type in ORIGIN_RESOLVERS)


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
    ``data: ErrorInfo``（``resp.data["message"]`` / ``resp.data["code"]``），
    不再有独立的 error 字段。
    """
    kind: str = "error"
    uri: Optional[ParsedURI] = None
    data: Any = None

    @classmethod
    def fail(cls, code: str, message: str, *, origin: str = "",
             extra: Optional[dict] = None,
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

class UriRegistry:
    """(runner, origin_type) → runner impl。"""

    def __init__(self) -> None:
        self._runners: dict[tuple[str, str], Any] = {}
        self._lock = threading.Lock()

    def register(self, runner: str, origin_type: str, impl: Any) -> None:
        key = (runner.lower(), origin_type.lower())
        with self._lock:
            self._runners[key] = impl

    def unregister(self, runner: str, origin_type: str) -> bool:
        key = (runner.lower(), origin_type.lower())
        with self._lock:
            return self._runners.pop(key, None) is not None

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

    # ---- 分派 ---- #

    def resolve(self, uri: str, *, token: "TokenLike | None" = None,
                **params: Any) -> Response:
        """语法解析 → 鉴权 → origin 产出内容 → runner 分派。

        - ``token``：**本次调用的调用者凭证**（调用链级，谁调用就用谁的），
          ``TokenLike | None``；裸文本必须在边界经 ``TokenStr.of()`` 转换
          （cookie / pipeline JSON / URI path），这里不再接受 str。
          ``None`` 由 ``SecurityManager.check`` 判为未认证。
        - 环境（assets_dir / lib / export_dir ...）不在这里传 —— 由 core 层
          的 ``AppContext`` 提供，origin 解析器按需取。

        未授权时**不解析 path**（连 origin 都不碰），避免给未授权请求
        透露任何布局信息。失败一律经 ``Response.fail`` 构造（data 为
        ``ErrorInfo``）。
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

        # ---- 鉴权（显式 token）：唯一鉴权点 ----
        from ..security import get_default_security
        caller = token                    # TokenLike | None（边界已归一，无裸 str）
        denial = get_default_security().check(caller, uri)
        if denial is not None:
            return Response.fail(
                denial.code, denial.message,
                origin=ORIGIN_SECURITY, uri=parsed)

        # ---- runner 分派（非法组合在注册期就不存在） ----
        runner = self._runners.get(parsed.key)
        if runner is None:
            return Response.fail(
                ERROR_CODE_UNSUPPORTED,
                f"不支持 {parsed.runner}:// on {parsed.origin_type}",
                origin=ORIGIN_RUNNER, uri=parsed)

        # ---- origin 产出内容（鉴权之后才解析 path） ----
        resolver = ORIGIN_RESOLVERS.get(parsed.origin_type)
        if resolver is None:
            return Response.fail(
                ERROR_CODE_UNSUPPORTED, f"未知 origin_type：{parsed.origin_type}",
                origin=ORIGIN_ORIGIN, uri=parsed)
        merged = {**parsed.query, **params}
        try:
            content = resolver(parsed.path, merged, caller)
        except ResourceError as e:
            return Response.fail(
                e.code, str(e), origin=ORIGIN_ORIGIN,
                extra=e.extra, uri=parsed)
        except ValueError as e:
            # 裸 ValueError 没有语义码，按 not_found 归类
            return Response.fail(
                ERROR_CODE_NOT_FOUND, str(e),
                origin=ORIGIN_ORIGIN, uri=parsed)
        except Exception as e:
            return Response.fail(
                ERROR_CODE_INTERNAL,
                f"资源解析失败：{type(e).__name__}: {e}",
                origin=ORIGIN_ORIGIN, uri=parsed)

        parsed = replace(parsed, content=content)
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


# =========================================================================== #
# UriFacade
# =========================================================================== #

class UriFacade:
    """绑定 registry + **调用者身份** 的薄封装：只有身份，无环境。

    环境（assets_dir / lib / ...）由 core 层的 AppContext 统一提供；
    token 是调用链级的（谁调用就用谁的），因此 facade 只带 token。
    """

    def __init__(self, registry: UriRegistry,
                 token: "TokenLike | None" = None) -> None:
        self._registry = registry
        self._token = token

    @property
    def token(self) -> "TokenLike | None":
        return self._token

    def bind(self, token: "TokenLike | None") -> "UriFacade":
        """派生一个换身份的 facade（registry 不变）。"""
        return UriFacade(self._registry, token)

    def send(self, operation: str, path: str, /, **kwargs: Any) -> Response:
        """send("get", "assets/sources/ns:bare/x.json") ≡ resolve("get://...")"""
        return self.resolve(f"{operation}://{path}", **kwargs)

    def resolve(self, uri: str, **params: Any) -> Response:
        return self._registry.resolve(uri, token=self.token, **params)


# =========================================================================== #
# 单例
# =========================================================================== #

_default_registry: Optional[UriRegistry] = None
_default_lock = threading.Lock()


def get_default_registry() -> UriRegistry:
    global _default_registry
    if _default_registry is None:
        with _default_lock:
            if _default_registry is None:
                reg = UriRegistry()
                from .runners import register_builtin_runners
                register_builtin_runners(reg)
                _default_registry = reg
    return _default_registry


def reset_default_registry() -> None:
    global _default_registry
    with _default_lock:
        _default_registry = None


__all__ = [
    "AssetRef", "ORIGIN_RESOLVERS", "register_origin", "parse_resource",
    "ParsedURI", "Response", "Parser",
    "UriRegistry", "UriFacade",
    "get_default_registry", "reset_default_registry",
    "is_anchor", "is_external",
]
