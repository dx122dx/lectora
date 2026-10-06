# -*- coding: utf-8 -*-
"""sources 子命令：查看 / 更新数据源。

默认动作 = 信息查看（``--info``）；``--list`` 只列全部源；``--update`` 才真正
更新。旧名 ``update`` 已改名：别名仍可被 argparse 识别，但在派发前就被拦下
（只提示、不执行，见 ``cli/_parser.py`` 与 ``cli/_main.py``）。
"""
from __future__ import annotations

import argparse
import sys
from typing import Optional, TypedDict

from ...content.library import Library
from ...core.app_context import AppContext, install_app_context
from ...core.config import AppConfig, ConfigError, SourceInfo
from ...core.console import console, err_console, get_logger, get_rich_hub
from ...core.identifier import IdentifierError, resolve
from ...pipeline.overrides import (apply_source_rules, load_rules,
                                   match_names)
from ...pipeline.source import (ensure_root_index, update_sources,
                                write_index_if_missing)
from .._lib import load_lib
from .._overrides import cli_rules


class SourceDict(TypedDict, total=False):
    """``sources`` 子命令喂给 ``update_sources`` 的源 dict（封闭键）。"""
    name: str
    _bare_name: str
    description: str
    path: str
    pipeline: Optional[list]
    parallel: Optional[bool]


def _resolve_targets(sources: list[SourceInfo], wanted: list[str]
                     ) -> tuple[list[SourceInfo], list[tuple[str, str]]]:
    """把裸名 / ns:name 解析为 SourceInfo 列表。

    返回 ``(todo, missing)``；``missing`` 的每项是 ``(输入名, 原因)`` —— 原因
    交给调用方决定怎么显示（「未找到」这类与调用方前缀重复，不必重复一遍；
    「同名多命名空间」「名字非法」才是用户真正要看的信息）。
    """
    tables: dict[str, dict[str, SourceInfo]] = {}
    for s in sources:
        tables.setdefault(s.namespace, {})[s.name] = s

    todo: list[SourceInfo] = []
    seen: set = set()
    missing: list[tuple[str, str]] = []
    for w in wanted:
        try:
            s = resolve(w, tables)
        except (IdentifierError, ValueError) as e:
            missing.append((w, str(e)))
            continue
        if id(s) not in seen:
            seen.add(id(s))
            todo.append(s)
    return todo, missing


def _show_missing(missing: list[tuple[str, str]]) -> None:
    """未命中的源：名字一行，原因只在能补充信息时才多印一行。"""
    for name, reason in missing:
        err_console.print(f"[red]未找到数据源: {name}[/red]")
        if reason and not reason.startswith("未找到"):
            err_console.print(f"[dim]  {reason}[/dim]")


def _show_list(sources: list[SourceInfo]) -> None:
    """列表模式：每源两行（合格名 / 命名空间 / 默认标记 / 描述 + 缩进的 path）。"""
    console.print(f"[bold]已配置数据源（{len(sources)} 个）：[/bold]")
    for s in sources:
        default_s = "[green]默认[/green]" if s.default else "[dim]非默认[/dim]"
        ns = s.namespace or "[dim]内置[/dim]"
        console.print(
            f"  [cyan]{s.qualified_name}[/cyan]  [{ns}]  {default_s}  "
            f"{s.description}")
        console.print(f"    [dim]path: {s.path}[/dim]")


def _show_info(sources: list[SourceInfo]) -> None:
    """详情模式：逐源打印命名空间 / 默认 / 描述 / path / 并行 / pipeline。"""
    if not sources:
        console.print("[dim]（无匹配的数据源）[/dim]")
        return
    for s in sources:
        console.print(f"[cyan]▸ {s.qualified_name}[/cyan]")
        console.print(f"  命名空间: {s.namespace or '（内置）'}")
        console.print(f"  默认    : {'是' if s.default else '否'}")
        console.print(f"  描述    : {s.description}")
        console.print(f"  path    : [dim]{s.path}[/dim]")
        # 未指定（None）= 交给 pipeline 判定（模块都支持并行才并行），不是「否」。
        console.print(f"  并行    : "
                      + ("自动" if s.parallel is None
                         else ("是" if s.parallel else "否")))
        if s.pipeline:
            console.print(f"  pipeline: [dim]{s.pipeline}[/dim]")


def _fail_usage(msg: str) -> None:
    """参数组合冲突：与 argparse 的用法错误同口径（退出码 2）。"""
    err_console.print(f"[red]{msg}[/red]")
    sys.exit(2)


def _overridden_sources(config: AppConfig) -> list[SourceInfo]:
    """源的最终列表：本地 / 插件配置 ← 覆盖表（命令行 ``--override`` 更晚应用）。

    覆盖表语法错 = 配置错误（退出 1）；写错目标名由引擎记 WARNING，不中断。
    """
    sources = config.sources()
    try:
        rules = load_rules(config.overrides_dir)
    except ConfigError as e:
        err_console.print(f"[red]覆盖表错误：{e}[/red]")
        err_console.print(f"[dim]请检查覆盖目录：{config.overrides_dir}[/dim]")
        sys.exit(1)
    if not rules:
        return sources
    return apply_source_rules(
        sources, rules, all_names=[s.qualified_name for s in sources])


def _run_update(args: argparse.Namespace, config: AppConfig,
                todo: list[SourceInfo], jobs: int) -> None:
    """真正更新：override → 根索引与环境注入 → update_sources → 收尾统计。"""
    # 更新会往 content 里写源目录 / 章节：根卷要先存在（只读动作不碰它）。
    ensure_root_index(config.vfs)

    # --override：命令行层（类别由命令上下文补；只作用于本次更新的源）
    rules = cli_rules(list(getattr(args, "override", None) or []), "source")
    if rules:
        todo_names = sorted({s.qualified_name for s in todo}
                            | {s.name for s in todo})
        for rule in rules:
            hits, _reason = match_names(rule.selector.targets, todo_names)
            if not hits:
                err_console.print(
                    f"[yellow]提示：--override 未作用于本次更新的任何源："
                    f"{rule.text}[/yellow]")
        todo = apply_source_rules(
            todo, rules,
            all_names=[s.qualified_name for s in config.sources()])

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
        f"（并行度 {jobs}）…[/cyan]")

    # 环境先行注入：源流水线的模块经 ``ctx.uri`` 访问 assets / content，且
    # 「每源身份」由 ``AppContext.root_token`` 派生 —— 都要求 update_sources
    # 之前装好 AppContext。这里刻意不挂 placeholder runner（更新期不触发
    # 占位符加载）；收尾的 load_lib 会以完整装配（含 runner）再装一次。
    install_app_context(AppContext.from_config(config, Library(config)))

    try:
        results = update_sources(
            src_dicts, config.vfs,
            jobs=jobs, hub=hub,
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


def cmd_sources(args: argparse.Namespace, config: AppConfig) -> None:
    log = get_logger("cli.sources")
    log.debug("cmd_sources action=%s source=%s jobs=%s override=%s",
              getattr(args, "action", "auto"),
              getattr(args, "source", None),
              getattr(args, "jobs", None),
              getattr(args, "override", None))

    if (err := config.sources_error()) is not None:
        files = ", ".join(str(p) for p in config.sources_files) \
            or "(未配置)"
        err_console.print(f"[red]数据源配置错误：{err}[/red]")
        err_console.print(f"[dim]请检查配置文件：{files}[/dim]")
        sys.exit(1)

    # 覆盖表先于命令行 --override 生效（三条路径都看覆盖后的最终值）
    sources = _overridden_sources(config)
    if not sources:
        err_console.print("[red]未配置任何数据源[/red]")
        sys.exit(1)

    action = str(getattr(args, "action", "auto") or "auto")
    if action == "auto":
        action = "info"
    wanted = list(getattr(args, "source", None) or [])
    overrides = list(getattr(args, "override", None) or [])
    jobs = getattr(args, "jobs", None)          # None = 用户没显式传 -j

    # --list：只列全部源（不接受源名过滤，也不接受只对更新有意义的参数）
    if action == "list":
        if wanted:
            _fail_usage("--list 不接受源名：要按名过滤请用 --info NAME")
        if overrides or jobs is not None:
            _fail_usage("--list 不接受 --override / -j：它们只在 --update 生效")
        _show_list(sources)
        return

    # --info（默认）：按源名过滤看详情
    if action == "info":
        if overrides or jobs is not None:
            _fail_usage("--info 不接受 --override / -j：它们只在 --update 生效")
        todo, missing = (_resolve_targets(sources, wanted)
                         if wanted else (sources, []))
        _show_missing(missing)
        if missing:
            sys.exit(1)
        _show_info(todo)
        return

    # --update：唯一会写盘 / 触网的路径
    if wanted:
        todo, missing = _resolve_targets(sources, wanted)
        if missing:
            _show_missing(missing)
            err_console.print(
                f"[dim]可用: "
                f"{', '.join(s.qualified_name for s in sources)}[/dim]")
            sys.exit(1)
        skipped = len(sources) - len(todo)
        if skipped:
            console.print(
                f"[dim]（跳过 {skipped} 个未指定的源）[/dim]")
    else:
        todo = [s for s in sources if s.default]
        skipped = len(sources) - len(todo)
        if skipped:
            console.print(
                f"[dim]（{skipped} 个非默认源已跳过）[/dim]")

    if not todo:
        err_console.print("[yellow]没有需要更新的源[/yellow]")
        sys.exit(1)

    _run_update(args, config, todo, 2 if jobs is None else int(jobs))


__all__ = ["cmd_sources"]
