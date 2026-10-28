# -*- coding: utf-8 -*-
"""``/debug`` 子树的 HTTP 处理：页面、静态资源、会话与执行端点。"""
from __future__ import annotations

import mimetypes
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional
from urllib.parse import unquote, urlparse

from ...core.paths import is_contained
from ...facade import Facade, FacadeError
from ...security import TokenLike, TokenStr
from ...typecheck import check_meta
from ..auth import _AUTH_PROBE
from ..contracts import (DebugContextRequest, DebugExecRequest,
                         DebugSessionRequest)
from . import log, settings
from .context import DebugContext
from .repl import ExecResult, run as run_code
from .sessions import STORE, DebugSession, SessionNotFound, _short

if TYPE_CHECKING:
    from ..server import ExportHandler

_STATIC_DIR = Path(__file__).resolve().parent / "static"

# 单条命令的源码上限：够写一大段调试脚本，又避免把请求体撑爆。
_MAX_CODE = 200_000


def handle(h: "ExportHandler", method: str) -> None:
    path = unquote(urlparse(h.path).path)
    if method == "GET":
        if path in ("/debug", "/debug/"):
            _page(h)
            return
        if path.startswith("/debug/static/"):
            _static(h, path[len("/debug/static/"):])
            return
        h._err("Not Found", 404)
        return
    if method == "POST":
        endpoint = {
            "/debug/api/session": _session,
            "/debug/api/exec": _exec,
            "/debug/api/contexts": _contexts,
            "/debug/api/contexts/select": _select,
            "/debug/api/close": _close,
        }.get(path)
        if endpoint is None:
            h._err("Not Found", 404)
            return
        endpoint(h)
        return
    h._err("Not Found", 404)


# --------------------------------------------------------------------------- #
# 鉴权 / 会话
# --------------------------------------------------------------------------- #

def _login(h: "ExportHandler") -> Optional[TokenLike]:
    """要求浏览器 cookie 里有**仍然有效**的 token。"""
    token = h._token()
    if token is None:
        h._err("未授权：缺少浏览器 token", 401)
        return None
    try:
        Facade(token).invoke(_AUTH_PROBE)
    except FacadeError:
        h._err("未授权：token 无效或已过期", 401)
        return None
    return token


def _owner(token: TokenLike) -> str:
    # token 续期不换串，所以摘要跨续期稳定，可安全作为会话归属键。
    return str(token.digest())


def _base_url(h: "ExportHandler") -> str:
    """WebApi 只能打本机；监听 0.0.0.0/:: 时回落到回环地址。"""
    host, port = h.server.server_address[:2]
    host = str(host)
    if host in ("", "0.0.0.0", "::", "[::]"):
        host = "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{int(port)}"


def _state(session: DebugSession) -> dict[str, Any]:
    return {
        "sessionId": session.id,
        "current": session.current,
        "contexts": [ctx.summary() for ctx in session.contexts.values()],
    }


def _session(h: "ExportHandler") -> None:
    token = _login(h)
    if token is None:
        return
    owner = _owner(token)
    body = check_meta(h._read_json_body(), DebugSessionRequest,
                      where="debug.session")
    existing = body.get("sessionId")
    if isinstance(existing, str) and existing:
        try:
            session = STORE.get(existing, owner)
        except SessionNotFound:
            session = None
        if session is not None:
            h._json(_state(session))
            return

    config = settings()
    session = STORE.create(
        owner, ttl=config.session_ttl, max_sessions=config.max_sessions)
    context = DebugContext("self", token, _base_url(h))
    session.contexts[context.name] = context
    session.current = context.name
    h._json(_state(session))


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #

def _exec(h: "ExportHandler") -> None:
    token = _login(h)
    if token is None:
        return
    body = check_meta(h._read_json_body(), DebugExecRequest,
                      where="debug.exec")
    session_id = body.get("sessionId")
    code = body.get("code")
    if not isinstance(session_id, str) or not session_id:
        h._err("缺少 sessionId", 400)
        return
    if not isinstance(code, str):
        h._err("缺少 code", 400)
        return
    if len(code) > _MAX_CODE:
        h._err(f"命令过长（上限 {_MAX_CODE} 字符）", 413)
        return

    try:
        session = STORE.get(session_id, _owner(token))
    except SessionNotFound:
        h._err("会话不存在或已回收，请刷新页面", 410)
        return

    config = settings()
    requested = body.get("context")
    context_name = requested if isinstance(requested, str) and requested else None
    started = time.monotonic()
    try:
        with session.lock:
            context = session.context(context_name)
            result: ExecResult = run_code(
                code, context, session.globals, dict(session.contexts),
                max_output=config.max_output, timeout=config.exec_timeout,
                proxied=config.proxied)
    except SessionNotFound:
        h._err("上下文不存在", 400)
        return

    elapsed = int((time.monotonic() - started) * 1000)
    log.debug("[debug-console] exec %s ctx=%s ok=%s %dms %d字符",
              _short(session_id), context.name, result["ok"],
              elapsed, len(code))
    h._json({**result, "sessionId": session.id,
             "context": context.name, "durationMs": elapsed})


# --------------------------------------------------------------------------- #
# 上下文管理
# --------------------------------------------------------------------------- #

def _contexts(h: "ExportHandler") -> None:
    token = _login(h)
    if token is None:
        return
    body = check_meta(h._read_json_body(), DebugContextRequest,
                      where="debug.contexts")
    session = _session_of(h, body, token)
    if session is None:
        return
    name = body.get("name")
    raw = body.get("token")
    if not isinstance(name, str) or not name.strip():
        h._err("缺少上下文名称", 400)
        return
    name = name.strip()
    if len(name) > 64:
        h._err("上下文名称过长（上限 64 字符）", 400)
        return
    if not isinstance(raw, str) or not raw:
        h._err("缺少明文 token", 400)
        return
    new_token = TokenStr.of(raw)
    if new_token is None:
        h._err("token 格式不合法", 400)
        return

    with session.lock:
        if name in session.contexts:
            h._err("上下文名称已存在", 409)
            return
        session.contexts[name] = DebugContext(name, new_token, _base_url(h))
    log.info("[debug-console] 上下文已注册 %s session=%s",
             name, _short(session.id))
    h._json(_state(session))


def _select(h: "ExportHandler") -> None:
    token = _login(h)
    if token is None:
        return
    body = check_meta(h._read_json_body(), DebugContextRequest,
                      where="debug.select")
    session = _session_of(h, body, token)
    if session is None:
        return
    name = body.get("name")
    if not isinstance(name, str) or name not in session.contexts:
        h._err("上下文不存在", 400)
        return
    with session.lock:
        session.current = name
    h._json(_state(session))


def _close(h: "ExportHandler") -> None:
    token = _login(h)
    if token is None:
        return
    body = check_meta(h._read_json_body(), DebugSessionRequest,
                      where="debug.close")
    session_id = body.get("sessionId")
    if not isinstance(session_id, str) or not session_id:
        h._err("缺少 sessionId", 400)
        return
    try:
        STORE.get(session_id, _owner(token))
    except SessionNotFound:
        h._err("会话不存在或已回收", 410)
        return
    STORE.drop(session_id)
    h._json({"ok": True})


def _session_of(h: "ExportHandler", body: Mapping[str, Any],
                token: TokenLike) -> Optional[DebugSession]:
    session_id = body.get("sessionId")
    if not isinstance(session_id, str) or not session_id:
        h._err("缺少 sessionId", 400)
        return None
    try:
        return STORE.get(session_id, _owner(token))
    except SessionNotFound:
        h._err("会话不存在或已回收，请刷新页面", 410)
        return None


# --------------------------------------------------------------------------- #
# 页面 / 静态资源
# --------------------------------------------------------------------------- #

def _page(h: "ExportHandler") -> None:
    html = _STATIC_DIR / "index.html"
    if not html.is_file():
        h._err("调试页面缺失", 500)
        return
    h._send(200, html.read_bytes(), "text/html; charset=utf-8")


def _static(h: "ExportHandler", rel: str) -> None:
    target = (_STATIC_DIR / rel).resolve()
    if not target.is_file() or not is_contained(target, _STATIC_DIR):
        h._err("Not Found", 404)
        return
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript",
                                              "application/json"):
        ctype += "; charset=utf-8"
    # 这些是调试页的子资源，不能再套 sandbox（否则样式/脚本拿不到执行权）
    h._put_body(200, target.read_bytes(), ctype, sandbox=False)
