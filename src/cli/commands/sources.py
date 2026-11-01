# -*- coding: utf-8 -*-
"""sources 子命令：``list``（列表）/ ``info``（详情）/ ``update``（更新）。

顶层 ``update`` 是旧名（现在须写 ``main.py sources update``）：在派发前拦下，
只提示、不执行（见 ``cli/_parser.py`` 与 ``cli/_main.py``）。
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional, cast

from ...core.config import AppConfig, ConfigError, SourceInfo, UpdatePolicy
from ...core.console import console, err_console, get_logger
from ...core.identifier import (Identifier, IdentifierError, match_names,
                                resolve)
from ...core.session import Session
from ...core.source_catalog import SourceCatalog
from ...pipeline.overrides import apply_source_rules, load_rules
from ...pipeline.source import (SourceSpec, ensure_root_index, update_sources,
                                write_index_if_missing)
from ...pipeline.sources_lock import (failures_blocked, is_due, load, record,
                                      save)
from ...plugin.registry import PluginRegistry
from ...security import TokenLike
from .._errors import fail
from .._exit import Exit
from .._overrides import cli_rules

if TYPE_CHECKING:
    from ...core.registry_domain import RegistryDomain


#: 不带 NAME 时更新的组：原 ``default`` 并入该标签。
DEFAULT_TAG = Identifier.builtin("default")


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


def _tags_text(s: SourceInfo) -> str:
    """标签的人读形式；无标签用破折号，避免看起来像字段缺失。"""
    return ", ".join(tag.qualified for tag in s.tags) or "—"


def _policy_text(p: UpdatePolicy) -> str:
    """策略摘要：只列非 0 项（``0`` = 不限制），全 0 → 破折号。"""
    parts: list[str] = []
    if p.interval:
        parts.append(f"interval={p.interval:g}s")
    if p.minimal_interval:
        parts.append(f"minimal_interval={p.minimal_interval:g}s")
    if p.timeout:
        parts.append(f"timeout={p.timeout:g}s")
    if p.max_failures:
        parts.append(f"max_failures={p.max_failures}")
    return " ".join(parts) or "—"


def _show_list(sources: list[SourceInfo]) -> None:
    """列表模式：每源两行（名称 / 标识 / 标签 / 描述 + 缩进 path）。

    **名称缺失时显示 id**（``name or id``）：名称是可选的人读信息，拿不到就显示
    标识 —— 不拿描述顶替（描述说的是「这是什么」，不是「它叫什么」）。
    """
    console.print(f"[bold]已配置数据源（{len(sources)} 个）：[/bold]")
    for s in sources:
        console.print(
            f"  [cyan]{s.name or s.id}[/cyan]  [dim]{s.qualified_name}[/dim]"
            f"  [dim]{_tags_text(s)}[/dim]  {s.description}")
        console.print(f"    [dim]path: {s.path}[/dim]")


def _info_text(s: SourceInfo) -> str:
    lines = [
        f"标识    : {s.qualified_name}",
        f"命名空间: {s.namespace or '（内置）'}",
        f"标签    : {_tags_text(s)}",
        f"版本    : {s.version}",
        f"策略    : {_policy_text(s.update_policy)}",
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


def _load_catalog(config: AppConfig,
                  registry: Optional[PluginRegistry] = None) -> SourceCatalog:
    """配置层加载器：错误直接按配置错误退出（只读文件，不建环境）。"""
    catalog = SourceCatalog(config, registry)
    err = catalog.error()
    if err is not None:
        files = ", ".join(str(p) for p in config.snapshot.sources) \
            or "(未配置)"
        fail(Exit.CONFIG, f"数据源配置错误：{err}",
             detail=f"请检查配置文件：{files}")
    return catalog


def _load_sources(config: AppConfig,
                  registry: Optional[PluginRegistry] = None) -> list[SourceInfo]:
    """读数据源：本地配置 + 插件贡献（只读文件，不建环境、不写盘）。"""
    return _load_catalog(config, registry).sources()


def _tag_groups(raw: Optional[list[str]]) -> list[list[str]]:
    """``-t`` 的每个值是一组：组内逗号 = 或，组间 = 且。"""
    groups: list[list[str]] = []
    for value in raw or []:
        parts = [p.strip() for p in str(value or "").split(",")]
        parts = [p for p in parts if p]
        if parts:
            groups.append(parts)
    return groups


def _filter_by_tags(sources: list[SourceInfo], groups: list[list[str]],
                    domain: "RegistryDomain[Identifier]") -> list[SourceInfo]:
    pool = sources
    for group in groups:
        ids: set[Identifier] = set()
        for tag in domain.match(group):
            # 多值域的 get 返回列表；类型上仍是 T | list[T]。
            ids.update(cast("list[Identifier]", domain.get(tag) or []))
        pool = [s for s in pool if s.identifier in ids]
    return pool


def _select(sources: list[SourceInfo], *,
            wanted: list[str],
            tag_groups: list[list[str]],
            domain: "RegistryDomain[Identifier]",
            out_of_date: bool,
            force: bool,
            table: dict,
            now: "datetime") -> tuple[list[SourceInfo], list[tuple[str, str]],
                                      list[SourceInfo], list[SourceInfo]]:
    """NAME ∩ tag ∩ 到期 ∩ 未超失败上限（``-f`` 解除最后一道）。

    返回 ``(目标, 未命中, 因失败上限跳过, 因未到期跳过)``；两类跳过只用于提示，
    不影响退出码。
    """
    todo = sources
    missing: list[tuple[str, str]] = []
    if wanted:
        todo, missing = _resolve_targets(todo, wanted)
    if tag_groups:
        todo = _filter_by_tags(todo, tag_groups, domain)

    blocked: list[SourceInfo] = []
    if not force:
        blocked = [s for s in todo
                   if failures_blocked(s.version, s.update_policy,
                                       table.get(s.qualified_name))]
        blocked_ids = {id(s) for s in blocked}
        todo = [s for s in todo if id(s) not in blocked_ids]

    stale: list[SourceInfo] = []
    if out_of_date:
        stale = [s for s in todo
                 if not is_due(s.version, s.update_policy,
                               table.get(s.qualified_name), now=now)]
        stale_ids = {id(s) for s in stale}
        todo = [s for s in todo if id(s) not in stale_ids]
    return todo, missing, blocked, stale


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


def _run_update(session: Session, token: TokenLike | None,
                todo: list[SourceInfo], all_sources: list[SourceInfo],
                jobs: int) -> tuple[int, int]:
    """真正更新：override → 根索引 → update_sources → 收尾统计。

    返回 ``(成功数, 总数)``，由调用方决定退出码（部分失败 6 / 全失败 1）。
    """
    # 环境由 Session 持有：源流水线经 ``ctx.reader``（Facade）访问 assets /
    # content，「每源身份」由入口授予的管理身份派生 —— 首次取 ctx 时才建 VFS。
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

    src_dicts: list[SourceSpec] = [
        {
            "id": s.qualified_name,
            "_bare_name": s.id,
            "description": s.description,
            "path": s.path,
            "pipeline": s.pipeline,
            "parallel": s.parallel,
            "_timeout": s.update_policy.timeout,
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
            parent_token=token,
        )
    except KeyboardInterrupt:
        err_console.print("\n[yellow]  ⊘ 已中断[/yellow]")
        raise

    # 状态写入集中在汇总阶段：并行线程不碰文件，整表读一次、写一次。
    lock_file = session.paths.sources_lock
    table = load(lock_file)
    versions = {s.qualified_name: s.version for s in todo}

    ok = 0
    for s in src_dicts:
        r = results.get(s["id"], (0, 0, "未运行"))
        n_dir, n_md, err = r
        if s["id"] in results:
            record(table, s["id"], versions.get(s["id"], 0), err is None)
        if err is not None:
            err_console.print(
                f"  [red]✘ {s['id']} 更新失败: {err}[/red]")
            continue
        write_index_if_missing(s, env.vfs)
        console.print(
            f"  [green]✔ {s['id']}：{n_dir} 目录、{n_md} 篇章节[/green]")
        ok += 1
    save(lock_file, table)

    lib2 = session.library
    total = len(lib2.collect([{"path": "", "kind": "dir"}]))
    console.print(
        f"[bold]更新完成（{ok}/{len(src_dicts)}）："
        f"content/ 共 {total} 篇章节。[/bold]")
    return ok, len(src_dicts)


def cmd_sources(session: Session, token: TokenLike | None) -> None:
    args = session.args
    config = session.config
    log = get_logger("cli.sources")
    log.debug("cmd_sources cmd=%s names=%s jobs=%s override=%s",
              getattr(args, "sources_cmd", None),
              getattr(args, "names", None),
              getattr(args, "jobs", None),
              getattr(args, "override", None))

    # 覆盖表先于命令行 --override 生效（三条路径都看覆盖后的最终值）
    catalog = _load_catalog(config, session.plugin_registry)
    sources = _overridden_sources(config, catalog.sources())
    domain = catalog.tags()
    table = load(session.paths.sources_lock)       # 只读：不建文件

    cmd = str(getattr(args, "sources_cmd", "") or "")
    wanted = list(getattr(args, "names", None) or [])
    raw_tags = getattr(args, "tag", None)
    out_of_date = bool(getattr(args, "out_of_date", False))

    # update 不带 NAME 也不带 -t = 「默认组 + 仅到期」；list/info 无参仍看全部。
    if cmd == "update" and raw_tags is None and not wanted:
        raw_tags = [DEFAULT_TAG.qualified]
        out_of_date = True

    todo, missing, blocked, stale = _select(
        sources, wanted=wanted, tag_groups=_tag_groups(raw_tags),
        domain=domain, out_of_date=out_of_date,
        force=bool(getattr(args, "force", False)),
        table=table, now=datetime.now(timezone.utc))

    _show_missing(missing)
    if missing:
        if cmd == "update":
            err_console.print(
                f"[dim]可用: "
                f"{', '.join(s.qualified_name for s in sources)}[/dim]")
        sys.exit(int(Exit.NOT_FOUND))

    if cmd == "list":
        if not todo:
            console.print("[dim]（无匹配的数据源）[/dim]")
        else:
            _show_list(todo)
        return

    if cmd == "info":
        _show_info(todo)
        return

    # update：唯一会写盘 / 触网的路径
    if blocked:
        console.print(
            f"[dim]（{len(blocked)} 个源连续失败达到上限，已跳过；"
            f"-f 可强制）[/dim]")
    if stale:
        console.print(f"[dim]（{len(stale)} 个源未到期，已跳过）[/dim]")

    if not todo:
        console.print("[dim]没有需要更新的源[/dim]")
        return

    jobs = getattr(args, "jobs", None)          # None = 用户没显式传 -j
    ok, total = _run_update(session, token, todo, sources,
                            2 if jobs is None else int(jobs))
    if ok == total:
        return
    sys.exit(int(Exit.PARTIAL if ok else Exit.FAIL))


__all__ = ["cmd_sources"]
