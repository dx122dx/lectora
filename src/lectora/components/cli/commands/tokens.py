# -*- coding: utf-8 -*-
"""tokens 命令节点：审计 / 签发 / 吊销 / 清理持久化 token。

只改 ``data/lock/tokens.json``；运行中的 browse 不感知，需重启（不做 IPC）。
命令层使用本节点的管理身份，不直接碰 ROOT。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from lectora.components.resource.origins import TokenInfoView
from lectora.components.security import (TokenKind, TokenLike, TokenStr)
from lectora.facade import Facade, FacadeError
from lectora.facade.tokens import TokensDomain
from lectora.utils.console import console, err_console, get_logger

from ..api import Cli
from ..component import CLI_PERMISSIONS
from ..errors import fail, fail_from_facade
from ..exit import Exit
from ..node import CommandNodeBase
from ..render import HelpSection, emit, table

if TYPE_CHECKING:
    from lectora.components.config import AppConfig

_log = get_logger("cli.tokens")


def _tokens(token: TokenLike) -> TokensDomain:
    """token 管理面（身份 = 本节点的管理 token）。"""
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


@Cli.register("tokens", permissions=CLI_PERMISSIONS,
              help="查看 / 签发 / 吊销 token",
              description="管理 data/lock/tokens.json。改动只对**之后启动**的 browse "
                          "生效；运行中的实例需重启。")
class TokensCommandNode(CommandNodeBase):
    dest = "tokens_cmd"
    exit_hints = ("0 成功 · 2 用法 · 3 配置 · 4 token 不存在 · "
                  "7 鉴权/内部身份 · 130 中断")
    help_blocks = (
        HelpSection("示例", "tokens-examples",
                    "  [cyan]main.py tokens list --prefix browse[/cyan]\n"
                    "  [cyan]main.py tokens info browse 039f3aa6[/cyan]\n"
                    "  [cyan]main.py tokens issue --prefix ext --permissions 'get://content/**'[/cyan]\n"
                    "  [cyan]main.py tokens revoke browse[/cyan]\n"
                    "  [cyan]main.py tokens prune[/cyan]"),
    )


@TokensCommandNode.register("list", permissions=CLI_PERMISSIONS,
                            help="列出 token（不含 ROOT / 内部身份）")
class TokensListCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("--prefix", default="", help="按 prefix 过滤")
        parser.add_argument("--kind", default="",
                            choices=["runtime", "persistent", "ephemeral"],
                            help="按 kind 过滤")
        parser.add_argument("--long", action="store_true", help="显示完整 digest")

    def run(self, args: argparse.Namespace) -> None:
        try:
            views = _tokens(self._token).list(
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


@TokensCommandNode.register("info", permissions=CLI_PERMISSIONS,
                            help="按 prefix + digest 前缀查看详情")
class TokensInfoCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("prefix", metavar="PREFIX")
        parser.add_argument("digest", metavar="DIGEST")

    def run(self, args: argparse.Namespace) -> None:
        prefix = str(getattr(args, "prefix", "") or "").strip()
        wanted = str(getattr(args, "digest", "") or "").strip()
        if not prefix or not wanted:
            fail(Exit.USAGE, "tokens info 需要 PREFIX 与 DIGEST")
        try:
            view = _tokens(self._token).query_digest(prefix, wanted)
        except FacadeError as e:
            fail_from_facade(e, what="读取 token 失败")
        console.print(_view_text(view))


@TokensCommandNode.register(
    "issue", permissions=CLI_PERMISSIONS,
    help="签发 token（默认 persistent；--ttl 省略 = 不过期）")
class TokensIssueCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("--kind", default="persistent",
                            choices=["runtime", "persistent", "ephemeral"],
                            help="默认 persistent；runtime/ephemeral 随本进程退出失效")
        parser.add_argument("--prefix", required=True, metavar="PREFIX")
        parser.add_argument("--permissions", required=True,
                            metavar="P1,P2", help="逗号分隔的 URI 通配符")
        parser.add_argument("--ttl", type=float, default=None,
                            help="有效期秒数；省略 = 不过期")
        parser.add_argument("--note", default="", help="备注（审计用）")
        parser.add_argument(
            "-p", "--print", dest="print_to", nargs="?", const="console",
            default="console", metavar="[console|FILE]",
            help="明文输出位置：console（默认）或文件路径；文件已存在则拒绝")

    def run(self, args: argparse.Namespace) -> None:
        token = self._token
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


@TokensCommandNode.register("revoke", permissions=CLI_PERMISSIONS,
                            help="按 prefix 退区，或按 digest 撤单枚")
class TokensRevokeCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("prefix", metavar="PREFIX")
        parser.add_argument("digest", nargs="?", default="", metavar="DIGEST",
                            help="省略 = 撤销整个 prefix 区")

    def run(self, args: argparse.Namespace) -> None:
        token = self._token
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


@TokensCommandNode.register("prune", permissions=CLI_PERMISSIONS,
                            help="清理已过期 token")
class TokensPruneCommandNode(CommandNodeBase):
    def run(self, args: argparse.Namespace) -> None:
        try:
            n = _tokens(self._token).prune()
        except FacadeError as e:
            fail_from_facade(e, what="清理 token 失败")
        console.print(f"[green]已清理过期 token：{n} 条[/green]")


__all__ = ["TokensCommandNode", "TokensInfoCommandNode",
           "TokensIssueCommandNode", "TokensListCommandNode",
           "TokensPruneCommandNode", "TokensRevokeCommandNode"]
