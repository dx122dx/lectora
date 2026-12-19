# -*- coding: utf-8 -*-
"""export 命令节点。"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from lectora.components.catalog.contracts import FormatItem
from lectora.components.catalog.views import FormatsComponent
from lectora.components.config import AppConfig, ConfigError
from lectora.components.config.component import ConfigComponent
from lectora.components.content.library import Library, LibraryComponent
from lectora.components.pipeline.export import (EXPORT_PERMISSIONS,
                                                EXPORT_TOKEN_TTL, export_task)
from lectora.components.pipeline.overrides import apply_format_rules
from lectora.components.pipeline.state import PipelineComponent
from lectora.components.resource.types import ExportTarget
from lectora.components.security import TokenLike
from lectora.components.task import Task, TaskSnapshot
from lectora.components.task.manager import TaskComponent
from lectora.core.session import Session
from lectora.facade import Facade, FacadeNotFound
from lectora.facade.content import ContentDomain
from lectora.typecheck import FreeDict
from lectora.utils.console import console, err_console, get_logger
from lectora.utils.identifier import match_names
from lectora.utils.text import validate_encoding

from ..api import Cli
from ..component import CLI_PERMISSIONS
from ..errors import fail
from ..exit import Exit
from ..node import CommandNodeBase
from ..overrides import OVERRIDE_HELP, _override_type, cli_rules
from ..render import HelpSection, emit, format_table


class ExportOpts(TypedDict, total=False):
    """``export`` 子命令解析出的导出选项（封闭键，全由 CLI flag 填充）。"""
    font: str
    size_pt: str
    line_height: str
    page_size: str
    margin_top_cm: str
    margin_bottom_cm: str
    margin_left_cm: str
    margin_right_cm: str
    encoding: str
    header: str
    page_numbers: str
    warm_images: str


def _encoding(value: str) -> str:
    """``--encoding`` 取值：任意 Python 编解码名（不认识 → argparse 报错）。"""
    try:
        return validate_encoding(value)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def _expand_targets(content: ContentDomain,
                    specs: list[str]) -> list[ExportTarget]:
    """把位置参数展开成 ``[{path, kind}, ...]``。"""
    targets: list[ExportTarget] = []
    for spec in specs:
        if not spec:
            continue
        s = spec.strip("/")
        if not s:
            continue

        if "-" in s and not s.startswith("-"):
            a, b = s.split("-", 1)
            dir_path, a_name = (a.rsplit("/", 1) if "/" in a else ("", a))
            if a_name.isdigit() and b.isdigit():
                lo, hi = sorted((int(a_name), int(b)))
                for c in content.children(dir_path, limit=0)["children"]:
                    name = str(c["name"] or "")
                    if c["kind"] == "md" and name.isdigit():
                        n = int(name)
                        if lo <= n <= hi:
                            targets.append({"path": c["path"], "kind": "md"})
                continue

        if "," in s:
            for part in s.split(","):
                part = part.strip().strip("/")
                if part:
                    targets.append(_spec_target(content, part))
            continue

        targets.append(_spec_target(content, s))

    seen: set[str] = set()
    out: list[ExportTarget] = []
    for t in targets:
        if t["path"] not in seen:
            seen.add(t["path"])
            out.append(t)
    return out


def _spec_target(content: ContentDomain, spec: str) -> ExportTarget:
    """按节点类型判 dir / md（读不到就按单章处理，交给导出链报错）。"""
    try:
        ch = content.read(spec, raw=True)
    except FacadeNotFound:
        return {"path": spec, "kind": "md"}
    return {"path": spec, "kind": "dir" if ch.get("is_dir") else "md"}


def _check_formats(session: Session, config: AppConfig) -> None:
    """导出格式配置有误就按 CONFIG 退出，不进入任务。"""
    err = session.get[FormatsComponent]().error()
    if err is None:
        return
    files = ", ".join(str(p) for p in config.snapshot.export_config) \
        or "(未配置)"
    fail(Exit.CONFIG, f"导出格式配置错误：{err}",
         detail=f"请检查配置文件：{files}")


def _list_formats(session: Session) -> None:
    """列出可用格式（本地配置 + 插件贡献）。"""
    rows = [{"id": f.get("id"), "name": f.get("name"),
             "description": f.get("description")}
            for f in session.get[FormatsComponent]().formats()]
    if not rows:
        console.print("[dim]（没有可用格式）[/dim]")
        return
    emit(format_table(rows))


def _resolve_format(session: Session, args: argparse.Namespace,
                    config: AppConfig) -> tuple[FormatItem, bool]:
    """定格式：文件覆盖表 → 命令行 --override 依次叠加。

    返回 ``(格式, 是否被覆盖)``；只有被覆盖时才需要把格式传进导出链。
    覆盖链只作用于 ``-f`` 指定的格式，其它格式走自身的默认导出。
    """
    formats = session.get[FormatsComponent]()
    fmt = formats.find(args.format)
    if fmt is None:
        names = ", ".join(f["id"] for f in formats.formats())
        fail(Exit.NOT_FOUND, f"未知格式: {args.format}",
             detail=f"可用: {names}")

    fmt_names = [str(f.get("id") or "") for f in formats.formats()]
    pipe = session.get[PipelineComponent]()
    try:
        file_rules = pipe.rules()
    except ConfigError as e:
        fail(Exit.CONFIG, f"覆盖表错误：{e}",
             detail=f"请检查覆盖目录：{pipe.overrides_dir}")
    overridden = bool(file_rules)
    if file_rules:
        fmt = apply_format_rules(fmt, file_rules, all_names=fmt_names,
                                 warn=pipe.warn)

    rules = cli_rules(list(getattr(args, "override", None) or []), "export")
    if rules:
        for rule in rules:
            hits, _reason = match_names(rule.selector.targets, fmt_names)
            if args.format not in hits:
                fail(Exit.CONFIG,
                     f"--override 引用了非当前格式 {args.format}：{rule.text}")
        fmt = apply_format_rules(fmt, rules, all_names=fmt_names, warn=pipe.warn)
        overridden = True
    return fmt, overridden


def _resolve_targets(args: argparse.Namespace,
                     token: TokenLike) -> list[ExportTarget]:
    """把 --spec 展开成目标列表；一个都没解析出来就按 NOT_FOUND 退出。"""
    targets = _expand_targets(
        Facade(token).content, args.spec or [""])
    if not targets:
        fail(Exit.NOT_FOUND, f"未找到目标 {args.spec}")
    return targets


def _build_opts(args: argparse.Namespace,
                config: AppConfig) -> tuple[FreeDict, "Path | None"]:
    """文档格式参数 → 导出链 opts，并解析 --output 的绝对路径。"""
    warm_images = (config.snapshot.export.warm_images
                   if args.warm_images is None
                   else bool(args.warm_images))
    opts = {
        "font": args.font,
        "size_pt": args.size,
        "line_height": args.line_height,
        "page_size": args.page_size,
        "margin_top_cm": args.margin_top,
        "margin_bottom_cm": args.margin_bottom,
        "margin_left_cm": args.margin_left,
        "margin_right_cm": args.margin_right,
        "encoding": args.encoding,
        "header": not args.no_header,
        "page_numbers": not args.no_page_numbers,
        "warm_images": warm_images,
    }
    output = (Path(args.output).expanduser().resolve()
              if args.output else None)
    return opts, output


def _submit_and_wait(*, session: Session, args: argparse.Namespace,
                     lib: Library, targets: list[ExportTarget], opts: FreeDict,
                     fmt: FormatItem, overridden: bool,
                     token: TokenLike) -> tuple[Task, TaskSnapshot]:
    """建任务、派生子 token、提交并等结束；返回 ``(任务, 快照)``。"""
    mgr = session.get[TaskComponent]()
    mgr.cleanup(force_sweep=True)
    task = mgr.create(
        "export", f"cli-{os.getpid()}-{time.time_ns()}",
        title=f"导出 {args.format}", token=token, render=True)
    child = task.derive_token(list(EXPORT_PERMISSIONS),
                              ttl=EXPORT_TOKEN_TTL)

    mgr.submit(task, lambda t: export_task(
        t, lib, targets, args.format, opts, name=args.name or "",
        token=child,
        fmt_override=fmt if overridden else None))

    try:
        snap = task.wait()
    except KeyboardInterrupt:
        task.cancel()
        task.wait(5)
        err_console.print("\n[yellow]导出已中断。[/yellow]")
        raise

    state = snap.get("state")
    if state == "cancelled":
        err_console.print("\n[yellow]导出已取消。[/yellow]")
        sys.exit(int(Exit.INTERRUPT))
    if state != "done":
        fail(Exit.TASK, f"导出失败: {snap.get('error') or state}")
    return task, snap


@Cli.register("export", permissions=CLI_PERMISSIONS,
              help="导出章节为指定格式",
              description="把章节导出为指定格式；-f 必填（--list 可先看可用格式）。")
class ExportCommandNode(CommandNodeBase):
    exit_hints = ("0 成功 · 2 用法 · 3 配置 · 4 格式/目标不存在 · "
                  "8 任务失败 · 130 中断")
    help_blocks = (
        HelpSection("导出格式", "export-formats",
                    "可用格式见 [cyan]main.py export --list[/cyan]"
                    "（含插件提供的格式）。"),
        HelpSection("覆盖规则", "override-rule", OVERRIDE_HELP),
    )

    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("spec", nargs="*", default=[],
                            help="目标（rel / 范围 / 逗号分隔）；空 = 全部")

        g_out = parser.add_argument_group("输出")
        g_out.add_argument("-f", "--format", default=None,
                           help="格式 id（--list 查看可用格式）")
        g_out.add_argument("--list", action="store_true",
                           help="列出可用格式（含插件贡献）后退出")
        g_out.add_argument("-o", "--output", default=None,
                           help="导出完成后从 tasks/product 复制到的位置")
        g_out.add_argument("--name", default="", help="输出文件名（不含扩展名）")
        g_out.add_argument("--encoding", type=_encoding, default="utf-8",
                           help="TXT 输出编码（任意 Python 编解码名，如 gb18030）")

        g_page = parser.add_argument_group("页面")
        g_page.add_argument("--page-size", default=None,
                            choices=["A4", "A5", "B5", "16K"], help="页面尺寸")
        g_page.add_argument("--margin-top", type=float, default=None,
                            help="上边距（mm）")
        g_page.add_argument("--margin-bottom", type=float, default=None,
                            help="下边距（mm）")
        g_page.add_argument("--margin-left", type=float, default=None,
                            help="左边距（mm）")
        g_page.add_argument("--margin-right", type=float, default=None,
                            help="右边距（mm）")

        g_font = parser.add_argument_group("字体与排版")
        g_font.add_argument("--font", default="",
                            help="字体（render 支持时生效）")
        g_font.add_argument("--size", type=float, default=None, help="字号 pt")
        g_font.add_argument("--line-height", type=float, default=None,
                            help="行距倍数")

        g_head = parser.add_argument_group("页眉页码")
        g_head.add_argument("--no-header", action="store_true",
                            help="不渲染页眉")
        g_head.add_argument("--no-page-numbers", action="store_true",
                            help="不渲染页码")

        g_adv = parser.add_argument_group("高级")
        g_adv.add_argument("--warm-images", dest="warm_images",
                           action="store_true", default=None,
                           help="导出时预热图片（覆盖 -cexport.warm-images）")
        g_adv.add_argument("--no-warm-images", dest="warm_images",
                           action="store_false", default=None,
                           help="导出时不预热、不按需下载图片（缺图渲染为占位符）")
        g_adv.add_argument(
            "--override", action="append", default=[],
            metavar="RULE", type=_override_type,
            help="临时覆盖当前导出格式的 pipeline（NAME 须等于 -f 值）；"
                 "语法见下方「覆盖规则」。",
        )

    def run(self, args: argparse.Namespace) -> None:
        session = self.session
        token = self._token
        config = session.get[ConfigComponent]()
        log = get_logger("cli.export")
        log.debug("export format=%r spec=%s output=%r name=%r override=%s",
                  args.format, args.spec, args.output, args.name,
                  getattr(args, "override", None))

        _check_formats(session, config)
        if getattr(args, "list", False):
            _list_formats(session)
            return
        if not getattr(args, "format", None):
            fail(Exit.USAGE, "导出需要 -f 格式 id",
                 detail="可用格式见 main.py export --list")

        fmt, overridden = _resolve_format(session, args, config)
        targets = _resolve_targets(args, token)
        opts, output = _build_opts(args, config)
        log.debug("export warm_images=%s", opts["warm_images"])

        task, snap = _submit_and_wait(
            session=session, args=args,
            lib=session.get[LibraryComponent](), targets=targets,
            opts=opts, fmt=fmt, overridden=overridden, token=token)

        product = task.product_dir()
        files = sorted(Path(p) for p in (snap.get("files") or {}).values())
        console.print(
            f"[green]✔ 已导出 {len(files)} 个文件到 {product}:[/green]")
        for f in files:
            console.print(f"  {f}")

        if output is not None:
            try:
                copied = task.copy_out(output)
            except Exception as e:  # noqa: BLE001 —— 产物已在 product，可重试
                fail(Exit.FAIL, f"复制到 {output} 失败: {e}")
            console.print(
                f"[green]↪ 已复制 {len(copied)} 个文件到 {output}[/green]")


__all__ = ["ExportCommandNode"]
