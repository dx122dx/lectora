# -*- coding: utf-8 -*-
"""tokens：审计 / 签发 / 吊销 / 清理持久化 token。

只改 ``data/lock/tokens.json``；运行中的 browse 不感知，需重启（不做 IPC）。
命令层使用 ``session.cli_token``，不直接碰 ROOT。
"""
from __future__ import annotations

import time
import urllib.parse
from pathlib import Path

from ...core.console import console, err_console, get_logger
from ...core.session import Session
from ...security import TokenKind, TokenStr
from .._errors import fail, fail_from_response
from .._exit import Exit
from .._render import emit, emit_sections, table

_log = get_logger("cli.tokens")


def _q(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def _resolve(session: Session, path: str, *, what: str,
             params: dict | None = None):
    resp = session.uri_registry.resolve(
        f"get://security/{path}", token=session.cli_token, **(params or {}))
    if not resp.ok:
        fail_from_response(resp, what=what)
    return resp.data


def _fmt_ts(value: float) -> str:
    if not value:
        return "不过期"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))


def _view_text(view: dict) -> str:
    perms = view.get("permissions") or []
    parent = str(view.get("parent") or "")
    renew = view.get("renew") or {}
    lines = [
        f"digest  : {view.get('digest', '')}",
        f"kind    : {view.get('kind', '')}",
        f"prefix  : {view.get('prefix', '')}",
        f"note    : {view.get('note') or ''}",
        f"签发    : {_fmt_ts(float(view.get('issued_at') or 0))}",
        f"过期    : {_fmt_ts(float(view.get('expires_at') or 0))}",
        f"父 token: {parent[:16] if parent else '-'}",
        f"可续期  : {'是' if renew.get('allowed') else '否'}",
        "权限    :",
    ]
    lines += [f"  {p}" for p in perms] or ["  （无）"]
    return "\n".join(lines)


def cmd_tokens(session: Session) -> None:
    args = session.args
    action = str(getattr(args, "tokens_cmd", "") or "")
    log = get_logger("cli.tokens")
    log.debug("tokens action=%s", action)

    if action == "list":
        _cmd_list(session)
        return
    if action == "info":
        _cmd_info(session)
        return
    if action == "issue":
        _cmd_issue(session)
        return
    if action == "revoke":
        _cmd_revoke(session)
        return
    if action == "prune":
        n = _resolve(session, "tokens/prune", what="清理 token 失败")
        console.print(f"[green]已清理过期 token：{n} 条[/green]")
        return
    fail(Exit.USAGE, f"未知 tokens 动作：{action}")


def _cmd_list(session: Session) -> None:
    args = session.args
    params = {}
    if getattr(args, "prefix", ""):
        params["prefix"] = args.prefix
    if getattr(args, "kind", ""):
        params["kind"] = args.kind
    views = _resolve(session, "tokens/list", what="读取 token 失败",
                     params=params) or []
    if not views:
        console.print("[dim]（没有 token）[/dim]")
        return
    long = bool(getattr(args, "long", False))
    rows = [{
        "digest": (v.get("digest", "") if long else str(v.get("digest", ""))[:12]),
        "kind": v.get("kind", ""),
        "prefix": v.get("prefix", ""),
        "expires": _fmt_ts(float(v.get("expires_at") or 0)),
        "note": v.get("note") or "",
    } for v in views]
    emit(table(rows, [("digest", "DIGEST"), ("kind", "KIND"),
                      ("prefix", "PREFIX"), ("expires", "EXPIRES"),
                      ("note", "NOTE")]))


def _cmd_info(session: Session) -> None:
    args = session.args
    prefix = str(getattr(args, "prefix", "") or "").strip()
    wanted = str(getattr(args, "digest", "") or "").strip()
    if not prefix or not wanted:
        fail(Exit.USAGE, "tokens info 需要 PREFIX 与 DIGEST")
    view = _resolve(
        session,
        f"tokens/query/@digest/{_q(prefix)}/{_q(wanted)}",
        what="读取 token 失败")
    console.print(_view_text(view))


def _cmd_issue(session: Session) -> None:
    args = session.args
    kind = str(getattr(args, "kind", "") or "persistent")
    try:
        TokenKind(kind)
    except ValueError:
        fail(Exit.USAGE, f"未知 tokenKind：{kind}")
    if kind == TokenKind.ROOT.value:
        fail(Exit.USAGE, "root 是启动级凭证，不能经 CLI 签发")

    prefix = str(getattr(args, "prefix", "") or "").strip()
    permissions = str(getattr(args, "permissions", "") or "").strip()
    if not prefix:
        fail(Exit.USAGE, "tokens issue 需要 --prefix")
    if not permissions:
        fail(Exit.USAGE, "tokens issue 需要 --permissions（逗号分隔）")

    params = {"permissions": permissions}
    ttl = getattr(args, "ttl", None)
    if ttl is not None:
        params["ttl"] = str(ttl)
    if getattr(args, "note", ""):
        params["note"] = args.note
    token = str(_resolve(
        session, f"tokens/derive/{_q(kind)}/{_q(prefix)}",
        what="签发 token 失败", params=params))
    parsed = TokenStr.of(token)
    if parsed is None:
        fail(Exit.FAIL, "签发结果不是合法 token（内部错误）")
    digest = str(parsed.digest())
    view = _resolve(session, f"tokens/query/@digest/{_q(prefix)}/{digest}",
                    what="回读 token 失败")

    out = str(getattr(args, "print_to", "console") or "console")
    if out == "console":
        # 明文只走 stdout；元数据走 stderr，便于 `TOKEN=$(...)` 捕获。
        print(token)
        err_console.print(f"[dim]digest={digest} prefix={prefix} "
                          f"kind={kind} expires={_fmt_ts(float(view.get('expires_at') or 0))}[/dim]")
        err_console.print("[yellow]明文只显示这一次；请立即保存。[/yellow]")
        return

    path = Path(out).expanduser()
    if path.exists():
        fail(Exit.USAGE, f"输出文件已存在：{path}")
    try:
        path.write_text(token + "\n", encoding="utf-8")
    except OSError as e:
        fail(Exit.FAIL, f"写入 token 文件失败：{e}")
    console.print(f"[green]已写入 {path}[/green]")
    console.print(f"[dim]digest={digest} prefix={prefix} "
                  f"kind={kind} expires={_fmt_ts(float(view.get('expires_at') or 0))}[/dim]")


def _cmd_revoke(session: Session) -> None:
    args = session.args
    prefix = str(getattr(args, "prefix", "") or "").strip()
    digest = str(getattr(args, "digest", "") or "").strip()
    if not prefix:
        fail(Exit.USAGE, "tokens revoke 需要 PREFIX")
    if prefix in ("cli", "app"):
        fail(Exit.DENIED, f"内部身份不可由 CLI 吊销：{prefix}")
    if digest:
        ok = _resolve(
            session, f"tokens/revoke/@digest/{_q(prefix)}/{_q(digest)}",
            what="吊销 token 失败")
    else:
        ok = _resolve(session, f"tokens/revoke/{_q(prefix)}",
                      what="吊销 token 失败")
    if ok:
        console.print(f"[green]已吊销[/green]  {prefix}"
                      + (f" / {digest}" if digest else "（整区）"))
    else:
        console.print("[yellow]没有匹配的 token[/yellow]")


__all__ = ["cmd_tokens"]
