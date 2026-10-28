# -*- coding: utf-8 -*-
"""调试上下文：一个 token + Facade + WebApi 的绑定。

``Facade`` 是唯一的进程内能力面；``WebApi`` 补上"以同一 token 调本机
``/api/*``"的能力，两者都只受 token 权限约束，不额外提权。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from email.message import Message
from typing import IO, Any, Optional

from ...facade import Facade
from ...security import TokenLike
from ..http_util import _COOKIE_NAME


class WebApiError(RuntimeError):
    """``/api/*`` 子请求失败（HTTP 非 2xx / 连接失败 / 非 JSON 之外的意外）。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """调试控制台只应访问本服务的固定前缀，3xx 一律当失败而不是跟过去。"""

    def redirect_request(  # noqa: N802
            self, req: urllib.request.Request, fp: IO[bytes], code: int,
            msg: str, headers: Message, newurl: str,
    ) -> Optional[urllib.request.Request]:
        return None


class WebApi:
    """以某个 token 调用本机 ``/api/*``。

    只允许 ``/api/`` 前缀，且 base URL 由服务端在创建上下文时固定为本机
    地址——用户代码无法把它指向外部主机。
    """

    def __init__(self, token: TokenLike, base_url: str) -> None:
        self._token: TokenLike = token
        self._base: str = base_url.rstrip("/")
        self._opener: urllib.request.OpenerDirector = \
            urllib.request.build_opener(_NoRedirect)

    def get(self, path: str, **query: Any) -> Any:
        """GET 一个 ``/api/...`` 路径；``query`` 作为查询参数。"""
        if query:
            sep = "&" if "?" in path else "?"
            path = path + sep + urllib.parse.urlencode(
                {k: str(v) for k, v in query.items()})
        return self._request("GET", path)

    def post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        """POST 一个 ``/api/...`` 路径；``body`` 以 JSON 发送。"""
        return self._request("POST", path, body)

    # ------------------------------------------------------------------ #

    def _request(self, method: str, path: str,
                 body: dict[str, Any] | None = None) -> Any:
        if not path.startswith("/api/"):
            raise WebApiError("WebApi 只允许 /api/ 前缀")
        headers = {
            "Cookie": f"{_COOKIE_NAME}={str(self._token)}",
            "Cache-Control": "no-store",
        }
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(
            self._base + path, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=30) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raise WebApiError(f"{method} {path} → HTTP {e.code}") from e
        except OSError as e:
            raise WebApiError(f"{method} {path} 请求失败：{e}") from e
        if not raw:
            return None
        text = raw.decode("utf-8", "replace")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text


class DebugContext:
    """REPL 里可切换的一组能力（token 固定，命名空间由会话共享）。"""

    def __init__(self, name: str, token: TokenLike, base_url: str) -> None:
        self.name: str = name
        self.token: TokenLike = token
        self.facade: Facade = Facade(token)
        self.webapi: WebApi = WebApi(token, base_url)

    def summary(self) -> dict[str, str]:
        """给前端的状态摘要——**绝不回传 token 文本**。"""
        token = self.token
        return {
            "name": self.name,
            "kind": token.kind.value,
            "prefix": token.prefix,
        }

    def __repr__(self) -> str:
        return f"<DebugContext {self.name!r} token={self.token!r}>"


__all__ = ["DebugContext", "WebApi", "WebApiError"]
