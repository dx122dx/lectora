# -*- coding: utf-8 -*-
"""update 子命令。"""
from __future__ import annotations

import argparse
import sys
from typing import TypedDict

from ...content.library import Library
from ...core.app_context import AppContext, install_app_context
from ...core.config import AppConfig, SourceInfo
from ...core.console import console, err_console, get_logger, get_rich_hub
from ...core.identifier import IdentifierError, resolve
from ...pipeline.source import (ensure_root_index, update_sources,
                                write_index_if_missing)
from .._lib import load_lib
from .._overrides import _apply_source_overrides, _group_overrides


class UpdateSourceDict(TypedDict, total=False):
    """``update`` 子命令喂给 ``update_sources`` 的源 dict（封闭键）。"""
    name: str
    _bare_name: str
    description: str
    path: str
    pipeline: str
    parallel: bool


def cmd_update(args: argparse.Namespace, config: AppConfig) -> None:
    log = get_logger("cli.update")
    log.debug("cmd_update jobs=%d filter=%s override=%s",
              args.jobs,
              getattr(args, "sources_filter", None),
              getattr(args, "override", None))

    ensure_root_index(config.vfs)

    if (err := config.sources_error()) is not None:
        files = ", ".join(str(p) for p in config.sources_files) \
            or "(未配置)"
        err_console.print(f"[red]数据源配置错误：{err}[/red]")
        err_console.print(f"[dim]请检查配置文件：{files}[/dim]")
        sys.exit(1)

    sources = config.sources()
    if not sources:
        err_console.print("[red]未配置任何数据源[/red]")
        sys.exit(1)

    wanted = list(getattr(args, "sources_filter", None) or [])
    if wanted:
        tables: dict[str, dict[str, SourceInfo]] = {}
        for s in sources:
            tables.setdefault(s.namespace, {})[s.name] = s

        todo: list[SourceInfo] = []
        seen: set = set()
        missing: list[str] = []

        for w in wanted:
            try:
                s = resolve(w, tables)
            except (IdentifierError, ValueError) as e:
                missing.append(f"{w}（{e}）")
                continue
            if id(s) not in seen:
                seen.add(id(s))
                todo.append(s)

        if missing:
            err_console.print(
                f"[red]未找到数据源: {', '.join(missing)}[/red]")
            err_console.print(
                f"[dim]可用: "
                f"{', '.join(s.qualified_name for s in sources)}[/dim]")
            sys.exit(1)

        skipped = len(sources) - len(todo)
        if skipped:
            console.print(f"[dim]（跳过 {skipped} 个未指定的源）[/dim]")
    else:
        todo = [s for s in sources if s.default]
        skipped = len(sources) - len(todo)
        if skipped:
            console.print(f"[dim]（{skipped} 个非默认源已跳过）[/dim]")

    if not todo:
        err_console.print("[yellow]没有需要更新的源[/yellow]")
        sys.exit(1)

    grouped = _group_overrides(getattr(args, "override", None) or [])
    if grouped:
        todo_names = {s.qualified_name for s in todo}
        todo_names |= {s.name for s in todo}
        unknown = set(grouped) - todo_names
        if unknown:
            err_console.print(
                f"[yellow]提示：--override 引用了未参与本次更新的源："
                f"{', '.join(sorted(unknown))}[/yellow]")
        try:
            todo = [_apply_source_overrides(
                        s, grouped, registry=config.plugin_registry)
                    for s in todo]
        except ValueError as e:
            err_console.print(f"[red]--override 应用失败：{e}[/red]")
            sys.exit(1)

    src_dicts = [
        {
            "name": s.qualified_name,
            "_bare_name": s.name,
            "description": s.description,
            "path": s.path,
            "pipeline": s.pipeline,
            "parallel": s.parallel,
        }
        for s in todo
    ]

    hub = get_rich_hub()
    console.print(
        f"[cyan]正在更新 {len(src_dicts)} 个源"
        f"（并行度 {args.jobs}）…[/cyan]")

    # 环境先行注入：源流水线的模块经 ``ctx.uri`` 访问 assets / content，且
    # 「每源身份」由 ``AppContext.root_token`` 派生 —— 都要求 update_sources
    # 之前装好 AppContext。这里刻意不挂 placeholder runner（更新期不触发
    # 占位符加载）；收尾的 load_lib 会以完整装配（含 runner）再装一次。
    install_app_context(AppContext.from_config(config, Library(config)))

    try:
        results = update_sources(
            src_dicts, config.vfs,
            jobs=args.jobs, hub=hub,
            lock_dir=config.lock_dir,
            registry=config.plugin_registry,
        )
    except KeyboardInterrupt:
        err_console.print("\n[yellow]  ⊘ 已中断[/yellow]")
        raise

    ok = 0
    for s in src_dicts:
        r = results.get(s["name"], (0, 0, "未运行"))
        n_dir, n_md, err = r
        if err is not None:
            err_console.print(
                f"  [red]✘ {s['name']} 更新失败: {err}[/red]")
            continue
        write_index_if_missing(s, config.vfs)
        console.print(
            f"  [green]✔ {s['name']}：{n_dir} 目录、{n_md} 篇章节[/green]")
        ok += 1

    lib2 = load_lib(config)
    total = len(lib2.collect([{"path": "", "kind": "dir"}]))
    console.print(
        f"[bold]更新完成（{ok}/{len(src_dicts)}）："
        f"content/ 共 {total} 篇章节。[/bold]")


__all__ = ["cmd_update"]