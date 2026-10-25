# -*- coding: utf-8 -*-
"""路由层：路径 → 端点处理。

端点函数只负责「取什么、回什么」；HTTP 原语（发响应 / 写流 / 取 token）都在
``server.ExportHandler`` 上，鉴权一律走 ``resolve``，路由层不做授权判定。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

from ..content.library import (ChildrenStream, SearchHit, SearchStream,
                              TreeNode)
from ..core.console import get_logger
from ..core.paths import is_valid_filename
from ..core.session import Session
from ..core.types import ExportTarget
from ..resource.types import ERROR_CODE_UNAUTHENTICATED, Chapter
from ..resource.uri import Parser
from ..security import RenewPolicy
from ..typecheck import check_meta, check_out, typecheck_enabled
from .assets import _collect_internal_uris, _warm_internal_uris
from .auth import (_AUTH_CLIENT_RE, _AUTH_GATE, _AUTH_PROBE, _auth_code_len,
                   _auth_code_shown, _auth_cookie_max_age, _auth_groups,
                   _auth_menu, _auth_token_max_ttl, _auth_token_ttl,
                   _permission_lines, _resolve_permissions)
from .contracts import AuthRequest, ExportRequest
from .formats import _formats_view
from .http_util import (_err_info, _http_status, _is_auth_error, _qint,
                        _set_cookie_header)
from .static_assets import _index_page

_log = get_logger("webview")


def dispatch_get(h) -> None:
    parsed = urlparse(h.path)
    path = unquote(parsed.path)
    # keep_blank_values：``?paths=`` 表示「根目录」这类显式空值
    # （各端点仍按 ``qs.get(k) or [""]`` 取值，行为与缺省一致）
    qs = parse_qs(parsed.query, keep_blank_values=True)
    lib = h.server.library
    tok = h._token()          # 调用者身份（cookie）；表里没有 → ""

    if path in ("/", "/index.html"):
        h._send(200, _index_page().encode("utf-8"),
                "text/html; charset=utf-8")
        return
    if path.startswith("/static/"):
        h._send_static(path[len("/static/"):])
        return
    if path == "/api/tree":
        offset = _qint(qs, "offset", 0)    # 断线续传兜底
        limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
        root_resp = Session.current().uri_registry.resolve(
            "get://content/", token=tok)
        if not h._reply(root_resp, not_found="根目录不存在"):
            return
        c = root_resp.data
        meta = c.get("meta") or {}
        resp = Session.current().uri_registry.resolve(
            "library://content/?query=children&iter=1"
            f"&offset={offset}&limit={limit}",
            token=tok)
        if not h._reply(resp):
            return
        stream = resp.data
        if not isinstance(stream, ChildrenStream):
            return h._err("目录流不可用", 500)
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
    if path == "/api/node":
        if "path" not in qs:               # 空值 = 根目录；缺参数 = 请求错误
            return h._err("缺少 path", 400)
        p = (qs.get("path") or [""])[0]
        offset = _qint(qs, "offset", 0)
        limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
        if p and not h._safe_rel(p):
            return h._err("路径不合法", 403)
        resp = Session.current().uri_registry.resolve(
            f"library://content/{p}?query=children&iter=1"
            f"&offset={offset}&limit={limit}", token=tok)
        if not h._reply(resp):
            return
        stream = resp.data
        if not isinstance(stream, ChildrenStream):
            return h._err("目录流不可用", 500)
        h._stream_items(stream, head={"total": stream.total},
                        item_type=TreeNode)
        return
    if path == "/api/search":
        q = (qs.get("q") or [""])[0]
        offset = _qint(qs, "offset", 0)
        limit = _qint(qs, "limit", 0)      # 0 = 全量（流式）
        resp = Session.current().uri_registry.resolve(
            "library://content/?query=search&iter=1"
            f"&q={quote(q, safe='')}&offset={offset}&limit={limit}",
            token=tok)
        if not h._reply(resp):
            return
        stream = resp.data
        if not isinstance(stream, SearchStream):
            return h._err("搜索流不可用", 500)
        h._stream_items(stream, head={"total": stream.total},
                        item_type=SearchHit)
        return
    if path == "/api/count":
        paths = qs.get("paths") or []
        counts: dict[str, int] = {}
        for p in paths:
            if p and not h._safe_rel(p):
                continue
            resp = Session.current().uri_registry.resolve(
                f"library://content/{p}?query=count", token=tok)
            if not resp.ok:
                code, msg = _err_info(resp)
                if _is_auth_error(code):
                    return h._err(msg, 401)
                continue
            counts.update((resp.data or {}).get("counts") or {})
        h._json({"counts": counts})
        return

    # ---- 授权探测：前端 ensureAuth() 用它决定是否弹窗 ----
    # 判定交给 resolve（SecurityManager.check 是唯一鉴权点）。
    # 未授权 → resp.data["code"] == "unauthorized" → authed=False；
    # 其余（通过 / 资源不存在）→ authed=True。
    if path == "/api/auth/check":
        resp = Session.current().uri_registry.resolve(_AUTH_PROBE, token=tok)
        code, _ = _err_info(resp)
        authed = resp.ok or not _is_auth_error(code)
        h._json({"authed": authed})
        return

    # ---- 当前授权摘要（query @self）：未授权也是 200，供授权面板显示 ----
    if path == "/api/auth/info":
        resp = Session.current().uri_registry.resolve(
            "get://security/tokens/query/@self", token=tok)
        if not resp.ok:
            # 无 cookie / 未识别 / 已吊销 / 无 @self 授权 → 未授权（fail-closed）
            h._json({"authorized": False})
            return
        info = resp.data if isinstance(resp.data, dict) else {}
        renew = info.get("renew")
        if not isinstance(renew, dict):
            renew = {}
        h._json({
            "authorized": True,
            "kind": str(info.get("kind") or ""),
            "prefix": str(info.get("prefix") or ""),
            "permissions": [str(p)
                            for p in (info.get("permissions") or ())],
            "issued_at": info.get("issued_at"),
            "expires_at": info.get("expires_at"),
            # 续期状态（前端面板据此显示"可续期 / 单次最多 / 最长至"）
            "renew": {
                "allowed": bool(renew.get("allowed")),
                "max_duration": float(renew.get("max_duration") or 0.0),
                "max_expires_at": float(renew.get("max_expires_at") or 0.0),
            },
        })
        return

    # ---- 权限覆盖判定（@self）：某组权限是否被当前 token 完整覆盖 ----
    # 前端用它给每个权限组打「✓ / ✗ / —」：鉴权仍全在 resolve 内
    # （``covers/@self`` 只判调用者自身）；未携带 token → covered=false。
    if path == "/api/auth/covers":
        perms = [p.strip()
                 for p in (qs.get("permissions") or [""])[0].split(",")
                 if p.strip()]
        if not perms:
            return h._err("缺少 permissions 参数", 400)
        resp = Session.current().uri_registry.resolve(
            "get://security/tokens/covers/@self?permissions="
            + quote(",".join(perms), safe=""), token=tok)
        if not resp.ok:
            code, msg = _err_info(resp)
            if code == ERROR_CODE_UNAUTHENTICATED:
                return h._json({"covered": False})
            return h._err(msg or "覆盖判定不可用", _http_status(code))
        h._json({"covered": bool(resp.data)})
        return

    # ---- 可申请权限组（来自 config，纯元数据，不涉及资源） ----
    # 前端据此渲染勾选框（type: required / default / optional）；
    # 实际签发只认组名，通配符映射留在服务端。
    if path == "/api/auth/permissions":
        h._json({"groups": _auth_menu(),
                 "asking_code": {"length": _auth_code_len()}})
        return

    # ---- 内部资源：<img src> 走这里 ----
    if path == "/api/internal":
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

    if path == "/api/chapter":
        if "path" not in qs:               # 空值 = 根目录；缺参数 = 请求错误
            return h._err("缺少 path", 400)
        p = (qs.get("path") or [""])[0]
        # 空 path = 根目录（目录页需要），只拦「有内容但不合法」的路径
        if p and not h._safe_rel(p):
            return h._err("路径不合法", 403)
        # 章节定位就是 ``get://content/<rel>``：交给 resolve，
        # 鉴权 + 分派一起走。无 cookie / 无效 cookie → 401。
        # 占位符加载还在跑 → 先返回 loading，让前端轮询，不阻塞首屏
        st = Session.current().uri_registry.resolve(
            f"get://task/item/placeholder/{quote(p, safe='')}", token=tok)
        if st.ok and str(st.data.data.get("state") or "") == "running":
            h._json({"state": "loading", "path": p})
            return
        try:
            resp = Session.current().uri_registry.resolve(
                f"get://content/{p}", token=tok)
        except Exception as e:
            _log.error("resolve(%s) 失败: %s", p, e, exc_info=True)
            return h._err(
                f"章节加载失败: {type(e).__name__}: {e}", 500)
        if not resp.ok:
            code, msg = _err_info(resp)
            return h._err(msg or "章节不存在", _http_status(code))
        c = resp.data

        # 出参内容契约校验：章节响应为热路径，仅在 typecheck 模式
        # （trace / debug）开启，避免拖慢首屏。
        if typecheck_enabled() and isinstance(c, dict):
            check_out(c, Chapter, where="reply/chapter")

        # 整批预热：把本章节 HTML 里所有内部 URI 展开成 http URL 后入队。
        # expand / submit 幂等：已缓存 / 已入队 / 已完成自动跳过。
        uris = _collect_internal_uris(c.get("html", ""))
        if uris:
            try:
                _warm_internal_uris(lib, tok, uris)
            except Exception as e:
                _log.debug("chapter submit 失败: %s", e)

        nav = lib.nav(p)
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

    if path == "/api/formats":
        resp = Session.current().uri_registry.resolve(
            "get://config/exports$formats", token=tok)
        if not h._reply(resp, not_found="导出格式不可用"):
            return
        h._json(_formats_view(resp.data, tok))
        return
    if path == "/api/task":
        kind = (qs.get("kind") or [""])[0]
        key = (qs.get("key") or [""])[0]
        if not kind or not key:
            return h._err("缺少 kind / key", 400)
        resp = Session.current().uri_registry.resolve(
            f"get://task/item/{kind}/{quote(key, safe='')}", token=tok)
        if not h._reply(resp, not_found="任务不存在"):
            return
        h._json(resp.data.data)
        return

    if path.startswith("/tasks/"):
        tail = path[len("/tasks/"):]
        kind, _, rest = tail.partition("/")
        tid, _, fname = rest.partition("/")
        # 产物名只允许**单段**：task/files 的键是 basename（safe_name 已把
        # 分隔符换成 `_`），多段路径不可能命中，明确拒绝并区分两类原因。
        if not is_valid_filename(kind) or not is_valid_filename(tid):
            return h._err("任务标识不合法", 403)
        if not fname or not is_valid_filename(fname):
            return h._err("产物名不合法（只能是单段文件名）", 403)
        resp = Session.current().uri_registry.resolve(
            f"get://task/item/{kind}/{tid}/{fname}", token=tok)
        if not h._reply(resp, not_found="文件不存在"):
            return
        with resp.data as f:
            h._serve_io(f, download_name=fname)
        return

    h._err("Not Found", 404)


def dispatch_post(h) -> None:
    parsed = urlparse(h.path)
    if parsed.path == "/api/auth/request":
        return _auth_request(h)
    if parsed.path == "/api/auth/renew":
        return _auth_renew(h)
    if parsed.path == "/api/auth/revoke":
        return _auth_revoke(h)
    if parsed.path != "/api/export":
        return h._err("Not Found", 404)

    try:
        length = int(h.headers.get("Content-Length") or 0)
        if length > 4 * 1024 * 1024:
            return h._err("请求过大")
        payload = json.loads(h.rfile.read(length).decode("utf-8"))
    except Exception as e:
        return h._err(f"请求解析失败: {e}")

    # 入参边界校验（已知键宽容，未知键放行；失败只记录、不改流程）
    if not isinstance(payload, dict):
        # check_meta 只记录不抛错；非对象请求体必须在这里挡掉，
        # 否则下面的 payload.get(...) 会 AttributeError → 500。
        return h._err("请求体必须是 JSON 对象", 400)
    check_meta(payload, ExportRequest, where="api/export")
    for t in payload.get("targets") or []:
        if isinstance(t, dict):
            check_meta(t, ExportTarget, where="api/export/target")

    targets = payload.get("targets")
    if not isinstance(targets, list) or not targets:
        return h._err("请先勾选要导出的内容")

    clean: list = []
    for t in targets:
        if not isinstance(t, dict):
            continue
        p = str(t.get("path", "")).strip("/")
        k = "dir" if t.get("kind") == "dir" else "md"
        # 空 path = 根目录：只接受「整目录」（勾选根目录 = 导出整库）
        if p and not h._safe_rel(p):
            continue
        if not p and k != "dir":
            continue
        clean.append({"path": p, "kind": k})
    if not clean:
        return h._err("目标不合法")

    fmt = str(payload.get("format") or "")
    if not fmt:
        return h._err("未指定导出格式")

    options = {
        "font": payload.get("font"),
        "size_pt": payload.get("size_pt"),
        "line_height": payload.get("line_height"),
        "page_size": payload.get("page_size"),
        "margin_top_cm": payload.get("margin_top"),
        "margin_bottom_cm": payload.get("margin_bottom"),
        "margin_left_cm": payload.get("margin_left"),
        "margin_right_cm": payload.get("margin_right"),
        "encoding": payload.get("encoding"),
        "header": payload.get("header"),
        "page_numbers": payload.get("page_numbers"),
        "warm_images": payload.get("warm_images"),
    }

    # 创建导出任务本身就是一次 resolve：origin 创建任务并返回其 URI，
    # 鉴权同样只发生在 resolve 内部（未授权 → 401）。
    # 导出线程更长命：这里传的是**调用者 token**，由 origin 在必要处
    # 派生子 token 给后台任务使用（身份仍是「谁调用就用谁的」的延伸）。
    resp = Session.current().uri_registry.resolve(
        f"get://task/new/export/{fmt}", token=h._token(),
        targets=clean, options=options,
        name=str(payload.get("name") or ""),
        output=str(h.server.output_dir or ""))
    if not resp.ok:
        code, msg = _err_info(resp)
        return h._err(msg or "导出失败", _http_status(code, default=400))
    h._json({"task_id": str(resp.data).rsplit("/", 1)[-1]})


def _auth_request(h) -> None:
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
    check_meta(payload, AuthRequest, where="api/auth/request")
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
        code=code, client_id=client, ttl=(float(ttl) or None),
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


def _auth_renew(h) -> None:
    """续期当前浏览器 token（``renew/@self``）：成功回新的过期时间。

    不可续期（未授予续期策略 / 已过期 / 已达 ``token-max-ttl`` 上限）
    → 401/403。前端静默忽略失败：真过期时数据请求会 401，由既有的
    ``ensureAuth()`` 流程接管重新申请。
    """
    resp = Session.current().uri_registry.resolve(
        "get://security/tokens/renew/@self", token=h._token())
    if not resp.ok:
        code, msg = _err_info(resp)
        return h._err(msg or "续期失败",
                      _http_status(code, default=403))
    data = resp.data if isinstance(resp.data, dict) else {}
    body = json.dumps({"ok": True, "expires_at": data.get("expires_at")},
                      ensure_ascii=False).encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.wfile.write(body)


def _auth_revoke(h) -> None:
    """撤销当前浏览器 token（``revoke/@self``）：成功后清 cookie。

    目标锁定调用者自身（``@self``），需要 ``get://security/tokens/*/@self``
    授权（内置 ``manage`` 组，required）。撤销成功即 ``Set-Cookie`` 置空
    （``Max-Age=0``）；前端随后强制刷新界面。
    """
    resp = Session.current().uri_registry.resolve(
        "get://security/tokens/revoke/@self", token=h._token())
    if not resp.ok:
        code, msg = _err_info(resp)
        return h._err(msg or "撤销失败", _http_status(code))
    body = json.dumps({"ok": True, "revoked": bool(resp.data)},
                      ensure_ascii=False).encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    # 置空 + Max-Age=0 = 删除该 cookie
    h.send_header("Set-Cookie", _set_cookie_header("", 0))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.wfile.write(body)
