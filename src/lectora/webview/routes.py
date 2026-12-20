# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""路由层：路径 → 端点处理。

端点函数只负责「取什么、回什么」；HTTP 原语（发响应 / 写流 / 取 token）都在
``server.ExportHandler`` 上，鉴权一律走 ``resolve``，路由层不做授权判定。
"""
from __future__ import annotations

import json
import re
import time
from typing import TYPE_CHECKING, Any, Callable, Optional, overload, cast
from urllib.parse import parse_qs, unquote, urlparse

from lectora.components.catalog.format_view import _formats_view
from lectora.components.content.library import SearchHit, TreeNode
from lectora.utils.console import get_logger
from lectora.utils.paths import is_valid_filename
from lectora.facade import (Facade, FacadeError, FacadeUnauthenticated,
                      FacadeUnauthorized)
from lectora.components.resource.types import Chapter
from lectora.components.resource.uri import Parser
from lectora.components.security import RenewPolicy
from lectora.typecheck import FreeDict, check_meta, check_out
from .assets import _collect_internal_uris, _warm_internal_uris
from .auth import (_AUTH_CLIENT_RE, _AUTH_GATE, _auth_code_len,
                   _auth_code_shown, _auth_cookie_max_age, _auth_groups,
                   _auth_menu, _auth_token_max_ttl, _auth_token_ttl,
                   _permission_lines, _resolve_permissions)
from .contracts import (AuthRequest, TaskActionRequest, TaskCreateRequest,
                        TaskSchemaRequest)
from .http_util import _err_info, _http_status, _qint, _set_cookie_header
from .static_assets import _index_page

if TYPE_CHECKING:
    from .server import ExportHandler

_log = get_logger("webview")


_GetHandler = Callable[["ExportHandler", dict[str, list[str]]], None]
_PostHandler = Callable[["ExportHandler"], None]


def _get_index(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    h._send(200, _index_page().encode("utf-8"),
            "text/html; charset=utf-8", cache="no-cache")
    return



def _get_static(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    path = unquote(urlparse(h.path).path)
    h._send_static(path[len("/static/"):])
    return



def _get_tree(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    offset = _qint(qs, "offset", 0)    # 断线续传兜底
    limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
    content = Facade(h._token()).content
    c = content.root()
    meta = c.get("meta") or {}
    stream = content.iter_children("", offset=offset, limit=limit)
    # 流式：首行 root + 全量条目数，随后逐条 TreeNode，末行 done
    h._stream_items(stream, head={
        "root": {
            "kind": "dir",
            "name": c.get("name", ""),
            "path": c.get("path", ""),
            "title": str(meta.get("title") or c.get("title")
                         or "根目录"),
            "description": str(meta.get("description") or ""),
            "source": str(meta.get("source") or ""),
        },
        "total": stream.total,
    }, item_type=TreeNode)
    return



def _get_node(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    if "path" not in qs:               # 空值 = 根目录；缺参数 = 请求错误
        return h._err("缺少 path", 400)
    p = (qs.get("path") or [""])[0]
    offset = _qint(qs, "offset", 0)
    limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
    if p and not h._safe_rel(p):
        return h._err("路径不合法", 403)
    stream = Facade(h._token()).content.iter_children(
        p, offset=offset, limit=limit)
    h._stream_items(stream, head={"total": stream.total},
                    item_type=TreeNode)
    return



def _get_search(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    q = (qs.get("q") or [""])[0]
    offset = _qint(qs, "offset", 0)
    limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
    stream = Facade(h._token()).content.iter_search(
        q, offset=offset, limit=limit)
    # 首行就可能还报不出总数：索引未建好时命中是**边扫边出**的，total 只能
    # 在扫完后补发（尾行，仍排在 done 之前）
    def _count_tail() -> FreeDict:
        return {"total": stream.count}

    h._stream_items(stream, head={"total": stream.total}, item_type=SearchHit,
                    tail=None if stream.total is not None else _count_tail)
    return



def _get_count(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    paths = qs.get("paths") or []
    content = Facade(h._token()).content
    counts: dict[str, int] = {}
    for p in paths:
        if p and not h._safe_rel(p):
            continue
        try:
            n = content.count(p)
        except (FacadeUnauthenticated, FacadeUnauthorized) as e:
            return h._err(e.message, 401)
        except FacadeError:
            continue                       # 单条取不到不拖垮整批
        counts[p.rstrip("/")] = n
    h._json({"counts": counts})
    return



def _get_auth_check(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    """``query/@self`` 能否走通：鉴权失败 → False，其余失败仍算"认得出"。"""
    try:
        Facade(h._token()).tokens.query_self()
    except (FacadeUnauthenticated, FacadeUnauthorized):
        return h._json({"authed": False})
    except FacadeError:
        return h._json({"authed": True})
    return h._json({"authed": True})



def _get_auth_info(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    try:
        info = Facade(h._token()).tokens.query_self()
    except FacadeError:
        # 无 cookie / 未识别 / 已吊销 / 无 @self 授权 → 未授权（fail-closed）
        h._json({"authorized": False})
        return
    renew = info["renew"]
    h._json({
        "authorized": True,
        "kind": info["kind"],
        "name": info["name"],
        "permissions": [str(p) for p in info["permissions"]],
        "issued_at": info["issued_at"],
        "expires_at": info["expires_at"],
        # 续期状态（前端面板据此显示"可续期 / 单次最多 / 最长至"）
        "renew": {
            "allowed": bool(renew["allowed"]),
            "max_duration": float(renew["max_duration"] or 0.0),
            "max_expires_at": float(renew["max_expires_at"] or 0.0),
        },
    })
    return



def _get_auth_covers(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    perms = [p.strip()
             for p in (qs.get("permissions") or [""])[0].split(",")
             if p.strip()]
    if not perms:
        return h._err("缺少 permissions 参数", 400)
    try:
        covered = Facade(h._token()).tokens.covers_self(perms)
    except FacadeUnauthenticated:
        return h._json({"covered": False})
    except FacadeError as e:
        return h._err(e.message or "覆盖判定不可用", _http_status(e.code))
    h._json({"covered": covered})
    return



def _get_auth_permissions(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    h._json({"groups": _auth_menu(),
             "asking_code": {"length": _auth_code_len()}})
    return



def _get_internal(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    lib = h.server.library
    tok = h._token()
    uri = (qs.get("uri") or [""])[0]
    if not uri:
        return h._err("缺少 uri", 400)
    # origin 白名单（防 SSRF）：external 永不可从 HTTP 进来
    parsed = Parser.parse(uri)
    if parsed.origin_type not in ("assets", "content"):
        return h._err("不支持的 origin_type", 403)
    # runner 也要卡：`http(s)://assets/...` 的 origin_type 恰好是
    # assets，但 resolve_as_asset 对 http(s) 会短路到下载队列
    #（asset.py），完全绕过 registry / SecurityManager —— 未鉴权
    # 也能让后端发外部请求并回读结果。http(s) 一律拒。
    if parsed.runner in ("http", "https"):
        return h._err("不支持的 runner", 403)
    # 鉴权 + 分派全在 resolve 里（SecurityManager.check）。
    # 无 cookie / 无效 cookie → data["code"] == unauthorized → 401。
    resp, asset = lib.asset_store.resolve_as_asset(
        uri, tok, allow_download=True)
    if not resp.ok:
        code, msg = _err_info(resp)
        return h._err(msg or "资源不可用",
                          _http_status(code))
    if asset is None or not asset.exists():
        return h._err("资源不可用", 404)
    return h._serve_asset(asset)



def _get_chapter(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    lib = h.server.library
    tok = h._token()
    facade = Facade(tok)
    if "path" not in qs:               # 空值 = 根目录；缺参数 = 请求错误
        return h._err("缺少 path", 400)
    p = (qs.get("path") or [""])[0]
    # 空 path = 根目录（目录页需要），只拦「有内容但不合法」的路径
    if p and not h._safe_rel(p):
        return h._err("路径不合法", 403)
    # 占位符加载还在跑 → 先返回 loading，让前端轮询，不阻塞首屏
    try:
        snap = facade.tasks.get("placeholder", p)
    except FacadeError:
        snap = None
    if snap and str(snap.get("state") or "") == "running":
        h._json({"state": "loading", "path": p})
        return
    try:
        c = facade.content.read(p)
    except FacadeError as e:
        return h._err(e.message or "章节不存在", _http_status(e.code))
    except Exception as e:
        _log.error("读取章节(%s) 失败: %s", p, e, exc_info=True)
        return h._err(
            f"章节加载失败: {type(e).__name__}: {e}", 500)

    # 出参内容契约校验：频率由 type.check.max-rate 控制，超出静默跳过。
    check_out(c, Chapter, where="reply/chapter")

    # 整批预热：把本章节 HTML 里所有内部 URI 展开成 http URL 后入队。
    # expand / submit 幂等：已缓存 / 已入队 / 已完成自动跳过。
    uris = _collect_internal_uris(c.get("html", ""))
    if uris:
        try:
            _warm_internal_uris(lib, tok, uris)
        except Exception as e:
            _log.debug("chapter submit 失败: %s", e)

    nav = facade.content.nav(p)
    # Chapter 是 TypedDict（运行时无保证）：键可能缺失 / 形态不符，
    # 直接下标会把「缺字段」变成 500，一律按缺省值降级。
    meta = c.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    chain = c.get("chain")
    chain = chain if isinstance(chain, list) else []
    h._json({
        "path": p,
        "title": str(c.get("title", "")),
        "name": str(c.get("name", "")),
        "author": str(meta.get("author", "")),
        "description": str(meta.get("description") or ""),
        "chain": [{"name": x.get("name", ""),
                   "title": x.get("title", "")}
                  for x in chain if isinstance(x, dict)],
        "html": c.get("html", ""),
        "index": nav["index"], "total": nav["total"],
        "prev": nav["prev"], "next": nav["next"],
        "is_dir": bool(c.get("is_dir")),
    })
    return



def _get_formats(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    tok = h._token()
    h._json(_formats_view(Facade(tok).config.formats(), tok))
    return


def _get_task_types(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    h._json(Facade(h._token()).tasks.types())
    return


def _get_tasks_list(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    kind = (qs.get("kind") or [""])[0]
    state = (qs.get("state") or [""])[0]
    h._json(Facade(h._token()).tasks.list(kind=kind, state=state))
    return


def _read_json_object(h: ExportHandler, *, limit: int = 4 * 1024 * 1024
                      ) -> Optional[FreeDict]:
    """读 JSON 对象请求体；失败时直接回错误并返回 ``None``。"""
    try:
        length = int(h.headers.get("Content-Length") or 0)
        if length > limit:
            h._err("请求过大")
            return None
        raw = h.rfile.read(length) if length > 0 else b""
        payload = json.loads(raw.decode("utf-8"))
    except Exception as e:  # noqa: BLE001 —— 请求体解析失败
        h._err(f"请求解析失败: {e}")
        return None
    if not isinstance(payload, dict):
        h._err("请求体必须是 JSON 对象", 400)
        return None
    return cast(FreeDict, payload)


def _payload_params(raw: object) -> Optional[FreeDict]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        return None
    return cast(FreeDict, raw)


def _post_task_schema(h: ExportHandler) -> None:
    payload = _read_json_object(h)
    if payload is None:
        return
    payload = check_meta(payload, TaskSchemaRequest,
                         where="api/task-types/schema")
    type_id = str(payload.get("type") or "").strip()
    if not type_id:
        return h._err("缺少任务类型", 400)
    params = _payload_params(payload.get("params"))
    if params is None:
        return h._err("params 必须是对象", 400)
    h._json(Facade(h._token()).tasks.schema(type_id, params=params))


def _post_tasks(h: ExportHandler) -> None:
    payload = _read_json_object(h)
    if payload is None:
        return
    payload = check_meta(payload, TaskCreateRequest, where="api/tasks")
    type_id = str(payload.get("type") or "").strip()
    if not type_id:
        return h._err("缺少任务类型", 400)
    params = _payload_params(payload.get("params"))
    if params is None:
        return h._err("params 必须是对象", 400)
    copy_to = str(h.server.output_dir or "")
    h._json(Facade(h._token()).tasks.create(
        type_id, params=params, copy_to=copy_to))


def _post_task_cancel(h: ExportHandler) -> None:
    payload = _read_json_object(h)
    if payload is None:
        return
    payload = check_meta(payload, TaskActionRequest,
                         where="api/tasks/cancel")
    kind = str(payload.get("kind") or "").strip()
    key = str(payload.get("key") or "").strip()
    if not kind or not key:
        return h._err("缺少 kind / key", 400)
    h._json(Facade(h._token()).tasks.cancel(kind, key))


def _post_task_delete(h: ExportHandler) -> None:
    payload = _read_json_object(h)
    if payload is None:
        return
    payload = check_meta(payload, TaskActionRequest,
                         where="api/tasks/delete")
    kind = str(payload.get("kind") or "").strip()
    key = str(payload.get("key") or "").strip()
    if not kind or not key:
        return h._err("缺少 kind / key", 400)
    Facade(h._token()).tasks.delete(kind, key)
    h._json({"deleted": True, "kind": kind, "key": key})



def _get_task(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    kind = (qs.get("kind") or [""])[0]
    key = (qs.get("key") or [""])[0]
    if not kind or not key:
        return h._err("缺少 kind / key", 400)
    h._json(Facade(h._token()).tasks.get(kind, key))
    return



def _get_tasks(h: ExportHandler, qs: dict[str, list[str]]) -> None:
    path = unquote(urlparse(h.path).path)
    tail = path[len("/tasks/"):]
    kind, _, rest = tail.partition("/")
    tid, _, fname = rest.partition("/")
    # 产物名只允许**单段**：task/files 的键是 basename（safe_name 已把
    # 分隔符换成 `_`），多段路径不可能命中，明确拒绝并区分两类原因。
    if not is_valid_filename(kind) or not is_valid_filename(tid):
        return h._err("任务标识不合法", 403)
    if not fname or not is_valid_filename(fname):
        return h._err("产物名不合法（只能是单段文件名）", 403)
    with Facade(h._token()).tasks.open_file(kind, tid, fname) as f:
        h._serve_io(f, download_name=fname)
    return


def _auth_request(h: ExportHandler) -> None:
    """浏览器申请授权：前端勾选权限组 → 控制台 y/N → 通过则 Set-Cookie。

    权限组由 ``config.json`` 的 ``server.auth.groups`` 定义，前端只提交
    组名（``{"groups": [...]}``）；未知组名一律丢弃（客户端不能自造
    通配符），``required`` 组始终授予。控制台能看到前端勾了什么组。
    body 缺失（老客户端）→ 按 required + default 组处理。

    人工核对码：前端 ``{"code": "…", "client_id": "…"}`` —— 位数由
    ``server.auth.asking-code.length`` 决定（0 = 不使用核对码，退回
    y/N）：需要时码缺失 / 位数不符 → 400；终端要求手敲浏览器窗口显示的
    号码（``shown-in-console`` 控制是否在控制台打印）。``client_id`` 只作
    询问分组键（同 client 只弹一次、异 client 排队各自问一次），
    **不是授权因子**。

    询问走 ``_AUTH_GATE``：并发请求按客户端的决定复用；
    **每次申请各自派生 token**（不同权限组不混发）。

    cookie 用 HttpOnly + SameSite=Lax：防止 JS 侧 XSS 窃取，
    同时让跨站 POST 拿不到 Set-Cookie 响应（CSRF 保护）。
    有效期由 ``server.auth.token-max-ttl`` 决定（0 = 退回 cookie-days，
    两者皆 0 = 会话级）—— 与 token 的续期上限对齐，cookie 不会先失效。

    token 是**短有效期 + 可续期**：``server.auth.token-ttl`` 决定单次
    时长，签发时折算成 ``RenewPolicy`` 随 token 下发（单次时长 +
    绝对上限），页面自己续期（见 ``/api/auth/renew``）。
    """
    payload = h._read_json_body()
    # 入参边界校验（已知键宽容，未知键放行；失败只记录、不改流程）
    payload = check_meta(payload, AuthRequest, where="api/auth/request")
    # 人工核对码：位数由配置决定；需要核对时缺失 / 位数不符 → 400（fail-closed）
    code_len = _auth_code_len()
    code = str(payload.get("code") or "")
    if code_len > 0:
        if not re.fullmatch(rf"\d{{{code_len}}}", code):
            return h._err(f"缺少有效的 {code_len} 位核对码", 400)
    else:
        code = ""            # 不使用核对码（退回 y/N 确认）
    client = str(payload.get("client_id") or "")
    if not _AUTH_CLIENT_RE.fullmatch(client):
        client = ""           # 形态非法 → 视作独立客户端（码才是比对凭证）
    raw = payload.get("groups")
    if raw is None:                # 老客户端：required + default
        ids: tuple[str, ...] = tuple(
            gid for gid, g in _auth_groups().items()
            if str(g.get("type") or "") in ("required", "default"))
    elif isinstance(raw, list):
        ids = tuple(str(x) for x in raw)
    else:
        return h._err("groups 必须是字符串列表", 400)

    picked, permissions = _resolve_permissions(ids)
    if not permissions:
        return h._err("未勾选任何有效权限组", 400)

    ttl = _auth_token_ttl()
    max_ttl = _auth_token_max_ttl()
    # 单次时长 > 0 才给续期策略：ttl = 0 表示"不过期"，此时续期没有意义
    renew = None
    if ttl > 0:
        renew = RenewPolicy(
            allowed=True, max_duration=float(ttl),
            max_expires_at=(time.time() + max_ttl if max_ttl > 0 else 0.0))
    token = _AUTH_GATE.decide(
        permissions, _permission_lines(picked, ttl, max_ttl),
        code=code, client_id=client,
        parent=getattr(h.server, "parent_token", None),
        ttl=(float(ttl) or None),
        renew=renew, code_len=code_len, shown=_auth_code_shown())
    if not token:
        return h._err("用户拒绝授权", 403)

    body = json.dumps({"ok": True, "groups": list(picked)},
                      ensure_ascii=False).encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Set-Cookie",
                  _set_cookie_header(str(token), _auth_cookie_max_age()))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.wfile.write(body)


def _auth_renew(h: ExportHandler) -> None:
    """续期当前浏览器 token（``renew/@self``）：成功回新的过期时间。

    不可续期（未授予续期策略 / 已过期 / 已达 ``token-max-ttl`` 上限）
    → 401/403。前端静默忽略失败：真过期时数据请求会 401，由既有的
    ``ensureAuth()`` 流程接管重新申请。
    """
    try:
        data = Facade(h._token()).tokens.renew_self()
    except FacadeError as e:
        return h._err(e.message or "续期失败",
                      _http_status(e.code, default=403))
    body = json.dumps({"ok": True, "expires_at": data["expires_at"]},
                      ensure_ascii=False).encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.wfile.write(body)


def _auth_revoke(h: ExportHandler) -> None:
    """撤销当前浏览器 token（``revoke/@self``）：成功后清 cookie。

    目标锁定调用者自身（``@self``），需要 ``get://security/tokens/*/@self``
    授权（内置 ``manage`` 组，required）。撤销成功即 ``Set-Cookie`` 置空
    （``Max-Age=0``）；前端随后强制刷新界面。
    """
    try:
        revoked = Facade(h._token()).tokens.revoke_self()
    except FacadeError as e:
        return h._err(e.message or "撤销失败", _http_status(e.code))
    body = json.dumps({"ok": True, "revoked": revoked},
                      ensure_ascii=False).encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    # 置空 + Max-Age=0 = 删除该 cookie
    h.send_header("Set-Cookie", _set_cookie_header("", 0))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.wfile.write(body)


_GET_ROUTES: dict[str, _GetHandler] = {
    "/": _get_index,
    "/index.html": _get_index,
    "/api/tree": _get_tree,
    "/api/node": _get_node,
    "/api/search": _get_search,
    "/api/count": _get_count,
    "/api/auth/check": _get_auth_check,
    "/api/auth/info": _get_auth_info,
    "/api/auth/covers": _get_auth_covers,
    "/api/auth/permissions": _get_auth_permissions,
    "/api/internal": _get_internal,
    "/api/chapter": _get_chapter,
    "/api/formats": _get_formats,
    "/api/task": _get_task,
    "/api/tasks": _get_tasks_list,
    "/api/task-types": _get_task_types,
}

_GET_PREFIX_ROUTES: tuple[tuple[str, _GetHandler], ...] = (
    ("/static/", _get_static),
    ("/tasks/", _get_tasks),
)

_POST_ROUTES: dict[str, _PostHandler] = {
    "/api/auth/request": _auth_request,
    "/api/auth/renew": _auth_renew,
    "/api/auth/revoke": _auth_revoke,
    "/api/task-types/schema": _post_task_schema,
    "/api/tasks": _post_tasks,
    "/api/tasks/cancel": _post_task_cancel,
    "/api/tasks/delete": _post_task_delete,
}


@overload
def _run(h: ExportHandler, fn: _PostHandler) -> None: ...


@overload
def _run(h: ExportHandler, fn: _GetHandler,
         arg: dict[str, list[str]]) -> None: ...


def _run(h: ExportHandler, fn: Any, arg: Any = None) -> None:
    """执行端点；``FacadeError`` 统一翻成 HTTP 状态（端点内没接住的兜底）。"""
    try:
        fn(h) if arg is None else fn(h, arg)
    except FacadeError as e:
        h._err(e.message or "请求失败", _http_status(e.code))


def dispatch_get(h: ExportHandler) -> None:
    parsed = urlparse(h.path)
    path = unquote(parsed.path)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    fn = _GET_ROUTES.get(path)
    if fn is not None:
        _run(h, fn, qs)
        return
    for prefix, fn in _GET_PREFIX_ROUTES:
        if path.startswith(prefix):
            _run(h, fn, qs)
            return
    h._err("Not Found", 404)


def dispatch_post(h: ExportHandler) -> None:
    parsed = urlparse(h.path)
    fn = _POST_ROUTES.get(parsed.path)
    if fn is not None:
        _run(h, fn)
        return
    h._err("Not Found", 404)
