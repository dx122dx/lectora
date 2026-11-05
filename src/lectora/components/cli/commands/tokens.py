# -*- coding: utf-8 -*-
"""tokens：审计 / 签发 / 吊销 / 清理持久化 token。

只改 ``data/lock/tokens.json``；运行中的 browse 不感知，需重启（不做 IPC）。
命令层使用入口授予的管理 token，不直接碰 ROOT。
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from lectora.utils.console import console, err_console, get_logger
from lectora.core.session import Session
from lectora.facade import Facade, FacadeError
from lectora.facade.tokens import TokensDomain
from lectora.components.resource.origins import TokenInfoView
from lectora.components.security import TokenKind, TokenLike, TokenStr
from ..errors import fail, fail_from_facade
from ..exit import Exit
from ..render import emit, table

_log = get_logger("cli.tokens")


def _tokens(token: TokenLike | None) -> TokensDomain:
    """token 管理面（身份 = 入口授予的管理 token）。"""
    return Facade(token).tokens


def _fmt_ts(value: float) -> str:
    if not value:
        return "不过期"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))


def _view_text(view: TokenInfoView) -> str:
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


def cmd_tokens(session: Session, token: TokenLike | None,
               args: argparse.Namespace) -> None:
    action = str(getattr(args, "tokens_cmd", "") or "")
    log = get_logger("cli.tokens")
    log.debug("tokens action=%s", action)

    if action == "list":
        _cmd_list(session, token, args)
        return
    if action == "info":
        _cmd_info(session, token, args)
        return
    if action == "issue":
        _cmd_issue(session, token, args)
        return
    if action == "revoke":
        _cmd_revoke(session, token, args)
        return
    if action == "prune":
        try:
            n = _tokens(token).prune()
        except FacadeError as e:
            fail_from_facade(e, what="清理 token 失败")
        console.print(f"[green]已清理过期 token：{n} 条[/green]")
        return
    fail(Exit.USAGE, f"未知 tokens 动作：{action}")


def _cmd_list(session: Session, token: TokenLike | None,
              args: argparse.Namespace) -> None:
    try:
        views = _tokens(token).list(
            prefix=str(getattr(args, "prefix", "") or ""),
            kind=str(getattr(args, "kind", "") or "") or None) or []
    except FacadeError as e:
        fail_from_facade(e, what="读取 token 失败")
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


def _cmd_info(session: Session, token: TokenLike | None,
              args: argparse.Namespace) -> None:
    prefix = str(getattr(args, "prefix", "") or "").strip()
    wanted = str(getattr(args, "digest", "") or "").strip()
    if not prefix or not wanted:
        fail(Exit.USAGE, "tokens info 需要 PREFIX 与 DIGEST")
    try:
        view = _tokens(token).query_digest(prefix, wanted)
    except FacadeError as e:
        fail_from_facade(e, what="读取 token 失败")
    console.print(_view_text(view))


def _cmd_issue(session: Session, token: TokenLike | None,
               args: argparse.Namespace) -> None:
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

    try:
        issued = str(_tokens(token).derive(
            kind, prefix, permissions, ttl=getattr(args, "ttl", None),
            note=str(getattr(args, "note", "") or "")))
    except FacadeError as e:
        fail_from_facade(e, what="签发 token 失败")
    parsed = TokenStr.of(issued)
    if parsed is None:
        fail(Exit.FAIL, "签发结果不是合法 token（内部错误）")
    digest = str(parsed.digest())
    try:
        view = _tokens(token).query_digest(prefix, digest)
    except FacadeError as e:
        fail_from_facade(e, what="回读 token 失败")

    out = str(getattr(args, "print_to", "console") or "console")
    if out == "console":
        # 明文只走 stdout；元数据走 stderr，便于 `TOKEN=$(...)` 捕获。
        print(issued)
        err_console.print(f"[dim]digest={digest} prefix={prefix} "
                          f"kind={kind} expires={_fmt_ts(float(view.get('expires_at') or 0))}[/dim]")
        err_console.print("[yellow]明文只显示这一次；请立即保存。[/yellow]")
        return

    path = Path(out).expanduser()
    if path.exists():
        fail(Exit.USAGE, f"输出文件已存在：{path}")
    try:
        path.write_text(issued + "\n", encoding="utf-8")
    except OSError as e:
        fail(Exit.FAIL, f"写入 token 文件失败：{e}")
    console.print(f"[green]已写入 {path}[/green]")
    console.print(f"[dim]digest={digest} prefix={prefix} "
                  f"kind={kind} expires={_fmt_ts(float(view.get('expires_at') or 0))}[/dim]")


def _cmd_revoke(session: Session, token: TokenLike | None,
                args: argparse.Namespace) -> None:
    prefix = str(getattr(args, "prefix", "") or "").strip()
    digest = str(getattr(args, "digest", "") or "").strip()
    if not prefix:
        fail(Exit.USAGE, "tokens revoke 需要 PREFIX")
    if prefix.startswith("component/"):
        fail(Exit.DENIED, f"内部身份不可由 CLI 吊销：{prefix}")
    try:
        ok = (_tokens(token).revoke_digest(prefix, digest) if digest
              else _tokens(token).revoke_zone(prefix))
    except FacadeError as e:
        fail_from_facade(e, what="吊销 token 失败")
    if ok:
        console.print(f"[green]已吊销[/green]  {prefix}"
                      + (f" / {digest}" if digest else "（整区）"))
    else:
        console.print("[yellow]没有匹配的 token[/yellow]")


__all__ = ["cmd_tokens"]
