# -*- coding: utf-8 -*-
"""export 子命令。"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import TypedDict

from ...content.library import Library
from ...core.app_context import AppContext
from ...core.config import AppConfig, ConfigError
from ...core.console import console, err_console, get_logger
from ...pipeline.export import (EXPORT_PERMISSIONS, EXPORT_TOKEN_TTL,
                                export_task)
from ...tasks import get_task_manager
from ...pipeline.overrides import (apply_format_rules, load_rules,
                                   match_names)
from .._lib import app_runtime_token, load_lib
from .._overrides import cli_rules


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


def _expand_targets(lib: Library, specs: list[str]) -> list[dict]:
    """把位置参数展开成 ``[{path, kind}, ...]``。"""
    targets: list[dict] = []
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
                for c in lib.children(dir_path, 0, 0)["children"]:
                    if c["kind"] == "md" and c["name"].isdigit():
                        n = int(c["name"])
                        if lo <= n <= hi:
                            targets.append({"path": c["path"], "kind": "md"})
                continue

        if "," in s:
            for part in s.split(","):
                part = part.strip().strip("/")
                if part:
                    targets.append(_spec_target(lib, part))
            continue

        targets.append(_spec_target(lib, s))

    seen: set = set()
    out: list[dict] = []
    for t in targets:
        if t["path"] not in seen:
            seen.add(t["path"])
            out.append(t)
    return out


def _spec_target(lib: Library, spec: str) -> dict:
    ch = lib.vfs.read(spec, load=False)
    if ch is not None and ch.is_volume:
        return {"path": spec, "kind": "dir"}
    return {"path": spec, "kind": "md"}


def cmd_export(args: argparse.Namespace, config: AppConfig) -> None:
    log = get_logger("cli.export")
    log.debug("cmd_export format=%r spec=%s output=%r name=%r override=%s",
              args.format, args.spec, args.output, args.name,
              getattr(args, "override", None))

    lib = load_lib(config, args.plugin_registry)
    env = AppContext.current()

    if (err := env.formats_error()) is not None:
        files = ", ".join(str(p) for p in config.snapshot.export_config) \
            or "(未配置)"
        err_console.print(f"[red]导出格式配置错误：{err}[/red]")
        err_console.print(f"[dim]请检查配置文件：{files}[/dim]")
        sys.exit(1)

    fmt = env.find_format(args.format)
    if fmt is None:
        names = ", ".join(f["id"] for f in env.formats())
        err_console.print(
            f"[red]未知格式: {args.format}[/red]（可用: {names}）")
        sys.exit(1)

    # 覆盖链：文件覆盖表 → 命令行 --override（后者为准）；都只作用于 -f 格式
    fmt_names = [str(f.get("id") or "") for f in env.formats()]
    try:
        file_rules = load_rules(config.snapshot.overrides)
    except ConfigError as e:
        err_console.print(f"[red]覆盖表错误：{e}[/red]")
        err_console.print(
            f"[dim]请检查覆盖目录：{config.snapshot.overrides}[/dim]")
        sys.exit(1)
    if file_rules:
        fmt = apply_format_rules(fmt, file_rules, all_names=fmt_names)

    rules = cli_rules(list(getattr(args, "override", None) or []), "export")
    if rules:
        for rule in rules:
            hits, _reason = match_names(rule.selector.targets, fmt_names)
            if args.format not in hits:
                err_console.print(
                    f"[red]--override 引用了非当前格式 "
                    f"{args.format}：{rule.text}[/red]")
                sys.exit(1)
        fmt = apply_format_rules(fmt, rules, all_names=fmt_names)

    targets = _expand_targets(lib, args.spec or [""])
    if not targets:
        err_console.print(f"[red]未找到目标 {args.spec}[/red]")
        sys.exit(1)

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

    log.debug("cmd_export warm_images=%s", warm_images)

    mgr = get_task_manager()
    mgr.cleanup(force_sweep=True)
    task = mgr.create(
        "export", f"cli-{os.getpid()}-{time.time_ns()}",
        title=f"导出 {args.format}", token=app_runtime_token(), render=True)
    child = task.derive_token(list(EXPORT_PERMISSIONS),
                              ttl=EXPORT_TOKEN_TTL)

    mgr.submit(task, lambda t: export_task(
        t, lib, targets, args.format, opts, name=args.name or "",
        token=child,
        fmt_override=fmt if (file_rules or rules) else None))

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
        sys.exit(130)
    if state != "done":
        err_console.print(
            f"[red]\n导出失败: {snap.get('error') or state}[/red]")
        sys.exit(1)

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
            err_console.print(f"[red]复制到 {output} 失败: {e}[/red]")
            sys.exit(1)
        console.print(
            f"[green]↪ 已复制 {len(copied)} 个文件到 {output}[/green]")


__all__ = ["cmd_export"]