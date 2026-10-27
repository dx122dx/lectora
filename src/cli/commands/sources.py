# -*- coding: utf-8 -*-
"""sources 子命令：``list``（列表）/ ``info``（详情）/ ``update``（更新）。

顶层 ``update`` 是旧名（现在须写 ``main.py sources update``）：在派发前拦下，
只提示、不执行（见 ``cli/_parser.py`` 与 ``cli/_main.py``）。
"""
from __future__ import annotations

import sys
from typing import Optional, TypedDict

from ...core.config import (AppConfig, ConfigError, SourceInfo,
                            collect_sources)
from ...core.console import console, err_console, get_logger
from ...core.identifier import IdentifierError, resolve
from ...core.session import Session
from ...pipeline.overrides import (apply_source_rules, load_rules,
                                   match_names)
from ...pipeline.source import (ensure_root_index, update_sources,
                                write_index_if_missing)
from .._errors import fail
from .._exit import Exit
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
        tables.setdefault(s.namespace, {})[s.id] = s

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
    """列表模式：每源两行（名称 / 标识 / 命名空间 / 默认 / 描述 + 缩进 path）。

    **名称缺失时显示 id**（``name or id``）：名称是可选的人读信息，拿不到就显示
    标识 —— 不拿描述顶替（描述说的是「这是什么」，不是「它叫什么」）。
    """
    console.print(f"[bold]已配置数据源（{len(sources)} 个）：[/bold]")
    for s in sources:
        default_s = "[green]默认[/green]" if s.default else "[dim]非默认[/dim]"
        ns = s.namespace or "[dim]内置[/dim]"
        console.print(
            f"  [cyan]{s.name or s.id}[/cyan]  [dim]{s.qualified_name}[/dim]"
            f"  [{ns}]  {default_s}  {s.description}")
        console.print(f"    [dim]path: {s.path}[/dim]")


def _info_text(s: SourceInfo) -> str:
    lines = [
        f"标识    : {s.qualified_name}",
        f"命名空间: {s.namespace or '（内置）'}",
        f"默认    : {'是' if s.default else '否'}",
        f"描述    : {s.description}",
        f"path    : [dim]{s.path}[/dim]",
        # 未指定（None）= 交给 pipeline 判定（模块都支持并行才并行），不是「否」。
        "并行    : " + ("自动" if s.parallel is None
                       else ("是" if s.parallel else "否")),
    ]
    if s.pipeline:
        lines.append(f"pipeline: [dim]{s.pipeline}[/dim]")
    return "\n".join(lines)


def _show_info(sources: list[SourceInfo]) -> None:
    """详情模式：逐源打印；多条时末尾带目录。"""
    if not sources:
        console.print("[dim]（无匹配的数据源）[/dim]")
        return
    if len(sources) == 1:
        s = sources[0]
        console.print(f"[cyan]▸ {s.name or s.id}[/cyan]")
        console.print(_info_text(s))
        return
    from .._render import emit_sections
    emit_sections(
        "数据源详情",
        [(s.name or s.id, _info_text(s)) for s in sources],
        toc_hint=lambda _name, i: f"main.py sources info {sources[i - 1].qualified_name}")


def _load_sources(config: AppConfig, registry=None) -> list[SourceInfo]:
    """读数据源：本地配置 + 插件贡献（只读文件，不建环境、不写盘）。"""
    try:
        return collect_sources(config.snapshot.sources, registry)
    except ConfigError as e:
        files = ", ".join(str(p) for p in config.snapshot.sources) \
            or "(未配置)"
        fail(Exit.CONFIG, f"数据源配置错误：{e}",
             detail=f"请检查配置文件：{files}")


def _overridden_sources(config: AppConfig,
                        sources: list[SourceInfo]) -> list[SourceInfo]:
    """源的最终列表：本地 / 插件配置 ← 覆盖表（命令行 ``--override`` 更晚应用）。

    覆盖表语法错 = 配置错误（退出 1）；写错目标名由引擎记 WARNING，不中断。
    """
    overrides_dir = config.snapshot.overrides
    try:
        rules = load_rules(overrides_dir)
    except ConfigError as e:
        fail(Exit.CONFIG, f"覆盖表错误：{e}",
             detail=f"请检查覆盖目录：{overrides_dir}")
    if not rules:
        return sources
    return apply_source_rules(
        sources, rules, all_names=[s.qualified_name for s in sources])


def _run_update(session: Session,
                todo: list[SourceInfo], all_sources: list[SourceInfo],
                jobs: int) -> tuple[int, int]:
    """真正更新：override → 根索引 → update_sources → 收尾统计。

    返回 ``(成功数, 总数)``，由调用方决定退出码（部分失败 6 / 全失败 1）。
    """
    # 环境由 Session 持有：源流水线经 ``ctx.reader``（Facade）访问 assets /
    # content，「每源身份」由 ``session.cli_token`` 派生 —— 首次取 ctx 时才建 VFS。
    args = session.args
    env = session

    # 更新会往 content 里写源目录 / 章节：根卷要先存在（只读动作不碰它）。
    ensure_root_index(env.vfs)

    # --override：命令行层（类别由命令上下文补；只作用于本次更新的源）
    rules = cli_rules(list(getattr(args, "override", None) or []), "source")
    if rules:
        todo_names = sorted({s.qualified_name for s in todo}
                            | {s.id for s in todo})
        for rule in rules:
            hits, _reason = match_names(rule.selector.targets, todo_names)
            if not hits:
                err_console.print(
                    f"[yellow]提示：--override 未作用于本次更新的任何源："
                    f"{rule.text}[/yellow]")
        todo = apply_source_rules(
            todo, rules,
            all_names=[s.qualified_name for s in all_sources])

    src_dicts = [
        {
            "id": s.qualified_name,
            "_bare_name": s.id,
            "description": s.description,
            "path": s.path,
            "pipeline": s.pipeline,
            "parallel": s.parallel,
        }
        for s in todo
    ]

    console.print(
        f"[cyan]正在更新 {len(src_dicts)} 个源"
        f"（并行度 {jobs}）…[/cyan]")

    try:
        results = update_sources(
            src_dicts, env.vfs,
            jobs=jobs,
            lock_dir=env.lock_dir,
            registry=env.plugin_registry,
            parent_token=session.cli_token,
        )
    except KeyboardInterrupt:
        err_console.print("\n[yellow]  ⊘ 已中断[/yellow]")
        raise

    ok = 0
    for s in src_dicts:
        r = results.get(s["id"], (0, 0, "未运行"))
        n_dir, n_md, err = r
        if err is not None:
            err_console.print(
                f"  [red]✘ {s['id']} 更新失败: {err}[/red]")
            continue
        write_index_if_missing(s, env.vfs)
        console.print(
            f"  [green]✔ {s['id']}：{n_dir} 目录、{n_md} 篇章节[/green]")
        ok += 1

    lib2 = session.ctx.lib
    total = len(lib2.collect([{"path": "", "kind": "dir"}]))
    console.print(
        f"[bold]更新完成（{ok}/{len(src_dicts)}）："
        f"content/ 共 {total} 篇章节。[/bold]")
    return ok, len(src_dicts)


def cmd_sources(session: Session) -> None:
    args = session.args
    config = session.config
    log = get_logger("cli.sources")
    log.debug("cmd_sources cmd=%s names=%s jobs=%s override=%s",
              getattr(args, "sources_cmd", None),
              getattr(args, "names", None),
              getattr(args, "jobs", None),
              getattr(args, "override", None))

    # 覆盖表先于命令行 --override 生效（三条路径都看覆盖后的最终值）
    sources = _overridden_sources(
        config, _load_sources(config, session.registry))

    cmd = str(getattr(args, "sources_cmd", "") or "")
    if cmd == "list":
        if not sources:
            console.print("[dim]（未配置数据源）[/dim]")
        else:
            _show_list(sources)
        return

    wanted = list(getattr(args, "names", None) or [])

    if cmd == "info":
        if not sources:
            if wanted:
                fail(Exit.NOT_FOUND, f"未找到数据源: {wanted[0]}")
            console.print("[dim]（未配置数据源）[/dim]")
            return
        todo, missing = (_resolve_targets(sources, wanted)
                         if wanted else (sources, []))
        _show_missing(missing)
        if missing:
            sys.exit(int(Exit.NOT_FOUND))
        _show_info(todo)
        return

    # update：唯一会写盘 / 触网的路径（list / info 的参数冲突由 argparse 拦）
    if not sources:
        if wanted:
            fail(Exit.NOT_FOUND, f"未找到数据源: {wanted[0]}")
        console.print("[dim]没有需要更新的源（未配置数据源）[/dim]")
        return

    if wanted:
        todo, missing = _resolve_targets(sources, wanted)
        if missing:
            _show_missing(missing)
            err_console.print(
                f"[dim]可用: "
                f"{', '.join(s.qualified_name for s in sources)}[/dim]")
            sys.exit(int(Exit.NOT_FOUND))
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
        console.print("[dim]没有需要更新的源[/dim]")
        return

    jobs = getattr(args, "jobs", None)          # None = 用户没显式传 -j
    ok, total = _run_update(session, todo, sources,
                            2 if jobs is None else int(jobs))
    if ok == total:
        return
    sys.exit(int(Exit.PARTIAL if ok else Exit.FAIL))


__all__ = ["cmd_sources"]
