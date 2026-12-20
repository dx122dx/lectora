# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""源更新共享编排：选择、覆盖应用、任务创建与后台并发执行。

CLI 与网页的「数据源更新」都经这里：规则 / 默认筛选 / 任务粒度 / 锁表记录 /
索引补齐只有一份实现；CLI 阻塞等结果，网页创建后后台执行并立即返回任务引用。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Optional, cast

from lectora.components.catalog import SourceInfo
from lectora.components.catalog.component import SourcesComponent
from lectora.components.config import ConfigError
from lectora.components.config.component import ConfigComponent
from lectora.components.content.vfs import VFS
from lectora.components.module.component import ModulesComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.pipeline.executor import pmap
from lectora.components.pipeline.overrides import Rule, apply_source_rules
from lectora.components.pipeline.source import (SourceSpec, _can_parallel,
                                                _source_key, download_source,
                                                ensure_root_index,
                                                write_index_if_missing)
from lectora.components.pipeline.sources_lock import (failures_blocked, is_due,
                                                      load, record, save)
from lectora.components.pipeline.component import PipelineComponent
from lectora.components.security import TokenLike
from lectora.components.task.component import TaskComponent
from lectora.components.task.manager import TaskManager
from lectora.core.session import Session
from lectora.utils.console import get_logger
from lectora.utils.identifier import (Identifier, IdentifierError, match_names,
                                      resolve)

if TYPE_CHECKING:
    from lectora.components.module.registry import ModuleRegistry
    from lectora.components.pipeline.state import Pipeline
    from lectora.utils.registry_domain import RegistryDomain

_log = get_logger("pipeline.source_update")

#: 不带 NAME / 标签更新时的默认组。
DEFAULT_TAG = Identifier.builtin("default")


class SourceSetupError(ValueError):
    """源更新的前置失败（配置 / 覆盖表）；``detail`` 供 CLI 补提示行。"""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.message: str = message
        self.detail: str = detail


@dataclass(frozen=True)
class SourceSelection:
    """按现有 CLI 口径筛选出的源集合。"""

    all_sources: list[SourceInfo]
    targets: list[SourceInfo]
    missing: list[tuple[str, str]]
    blocked: list[SourceInfo]
    stale: list[SourceInfo]


@dataclass
class SourceUpdateRun:
    """一次多源更新的句柄：任务引用、结果与完成信号。"""

    tasks: list[Any] = field(default_factory=list)
    results: dict[str, tuple[int, int, Optional[Exception | str]]] = \
        field(default_factory=dict)
    done: threading.Event = field(default_factory=threading.Event)
    error: Optional[BaseException] = None


# --------------------------------------------------------------------------- #
# 选择
# --------------------------------------------------------------------------- #


def _resolve_targets(sources: list[SourceInfo], wanted: list[str]
                     ) -> tuple[list[SourceInfo], list[tuple[str, str]]]:
    """把裸名 / ns:name 解析为 SourceInfo 列表；返回 ``(命中, 未命中及原因)``。"""
    tables: dict[str, dict[str, SourceInfo]] = {}
    for s in sources:
        tables.setdefault(s.namespace, {})[s.id] = s

    todo: list[SourceInfo] = []
    seen: set[int] = set()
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
            table: dict[str, Any],
            now: datetime,
            ) -> tuple[list[SourceInfo], list[tuple[str, str]],
                       list[SourceInfo], list[SourceInfo]]:
    """应用 NAME ∩ 标签 ∩ 到期 ∩ 失败上限；返回 ``(目标, 未命中, 超限, 未到期)``。"""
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


def overridden_sources(pipe: "Pipeline",
                       sources: list[SourceInfo]) -> list[SourceInfo]:
    """源的最终列表：配置源 ← 覆盖表（配置错误 → :class:`SourceSetupError`）。"""
    try:
        rules = pipe.rules()
    except ConfigError as e:
        raise SourceSetupError(
            f"覆盖表错误：{e}",
            detail=f"请检查覆盖目录：{pipe.overrides_dir}") from e
    if not rules:
        return sources
    return apply_source_rules(
        sources, rules, all_names=[s.qualified_name for s in sources],
        warn=pipe.warn)


def select_sources(*, names: Iterable[str] = (),
                   tags: Optional[Iterable[str]] = None,
                   out_of_date: bool = False,
                   force: bool = False,
                   update: bool = False) -> SourceSelection:
    """读取配置并按现有 CLI 机制筛选源（纯逻辑，不打印 / 不退出）。"""
    session = Session.current()
    config = session.get[ConfigComponent]()
    catalog = session.get[SourcesComponent]()
    err = catalog.error()
    if err is not None:
        files = ", ".join(str(p) for p in config.snapshot.sources) or "(未配置)"
        raise SourceSetupError(
            f"数据源配置错误：{err}",
            detail=f"请检查配置文件：{files}")
    sources = overridden_sources(session.get[PipelineComponent](),
                                 catalog.sources())
    domain = catalog.tags()
    table = load(session.get[PathsComponent]().sources_lock)

    wanted = [str(x) for x in names if str(x).strip()]
    raw_tags: Optional[list[str]] = None if tags is None else list(tags)
    if update and raw_tags is None and not wanted:
        raw_tags = [DEFAULT_TAG.qualified]
        out_of_date = True

    todo, missing, blocked, stale = _select(
        sources, wanted=wanted, tag_groups=_tag_groups(raw_tags),
        domain=domain, out_of_date=out_of_date, force=force,
        table=table, now=datetime.now(timezone.utc))
    return SourceSelection(all_sources=sources, targets=todo,
                           missing=missing, blocked=blocked, stale=stale)


def parse_source_rules(items: Iterable[str]) -> list[Rule]:
    """网页提交的覆盖规则文本 → ``Rule`` 列表（类别默认并于 source）。"""
    from .overrides import OverrideError, parse_rule

    rules: list[Rule] = []
    for raw in items:
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            rule = parse_rule(text, default_category="source",
                              where="override")
        except OverrideError as e:
            raise ValueError(str(e)) from e
        if "source" not in rule.selector.categories:
            raise ValueError(
                f"覆盖规则类别必须包含 source：{rule.text}")
        rules.append(rule)
    return rules


def apply_override_rules(targets: list[SourceInfo],
                         all_sources: list[SourceInfo],
                         rules: Iterable[Rule], *, warn: Any = None
                         ) -> list[SourceInfo]:
    """把本次更新的临时覆盖规则应用到目标源子集（目标全集判定留给告警）。"""
    active = list(rules)
    if not active:
        return list(targets)
    return apply_source_rules(
        targets, active, all_names=[s.qualified_name for s in all_sources],
        warn=warn)


def unmatched_rule_targets(rules: Iterable[Rule],
                           sources: list[SourceInfo]) -> list[Rule]:
    """筛选出 selector.targets 未命中任何目标源的规则（CLI 提示用）。"""
    names: set[str] = set()
    for s in sources:
        names.add(s.qualified_name)
        names.add(s.id)
    out: list[Rule] = []
    for rule in rules:
        hits, _reason = match_names(rule.selector.targets, sorted(names))
        if not hits:
            out.append(rule)
    return out


def source_specs(sources: list[SourceInfo]) -> list[SourceSpec]:
    """SourceInfo → 源执行规格（与 CLI 原有字段一致）。"""
    return [
        {
            "id": s.qualified_name,
            "_bare_name": s.id,
            "description": s.description,
            "path": s.path,
            "pipeline": s.pipeline,
            "parallel": s.parallel,
            "_timeout": s.update_policy.timeout,
            "_version": s.version,
        }
        for s in sources
    ]


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #


def _run_one(spec: SourceSpec, task: Any, *, vfs: VFS, jobs: int,
             lock_dir: Optional[Path], modules: Optional["ModuleRegistry"],
             parent_token: TokenLike, mgr: TaskManager) -> tuple[
                 int, int, Optional[Exception | str]]:
    """提交并等待单源任务；失败 / 超时折成结果表里的原因。"""
    sid = _source_key(spec)
    if task._deleted:
        return (0, 0, "任务已删除")
    box: dict[str, tuple[int, int]] = {}

    def _fn(t: Any) -> None:
        box["n"] = download_source(
            spec, vfs, task=t, lock_dir=lock_dir, modules=modules,
            parent_token=parent_token, jobs=jobs)

    try:
        mgr.submit(task, _fn)
    except RuntimeError as e:
        err = RuntimeError(str(e))
        _log.warning("源 %s 更新失败：%s", sid, err)
        return (0, 0, err)

    # timeout 只能尽力而为：到点置取消标志，任务在检查点退出；
    # 卡在单次请求里的源要等该请求返回（线程无法安全强杀）。
    timeout = float(spec.get("_timeout") or 0)
    snap = task.wait(timeout if timeout else None)
    if timeout and snap.get("state") == "running":
        task.cancel()
        snap = task.wait()
        err = f"超时（{timeout:g}s）"
        _log.warning("源 %s %s", sid, err)
        return (0, 0, err)

    if snap.get("state") == "done" and "n" in box:
        return (*box["n"], None)
    err = RuntimeError(snap.get("error") or snap.get("state") or "更新失败")
    _log.warning("源 %s 更新失败：%s", sid, err)
    _log.debug("source %s 失败详情", sid, exc_info=True)
    return (0, 0, err)


def _drive(run: SourceUpdateRun, specs: list[SourceSpec], *, vfs: VFS,
           jobs: int, lock_dir: Optional[Path],
           modules: Optional["ModuleRegistry"], parent_token: TokenLike) -> None:
    session = Session.current()
    mgr = session.get[TaskComponent]()
    pairs = list(zip(specs, run.tasks))
    results = run.results
    parallel: list[tuple[SourceSpec, Any]] = []
    serial: list[tuple[SourceSpec, Any]] = []
    for spec, task in pairs:
        (parallel if _can_parallel(spec, modules=modules)
         else serial).append((spec, task))

    _log.info("批量更新开始：共 %d 个源（并行 %d / 串行 %d），并行度 %d",
              len(specs), len(parallel), len(serial), jobs)
    t0 = time.monotonic()

    def _one(pair: tuple[SourceSpec, Any]) -> tuple[int, int,
                                                   Optional[Exception | str]]:
        spec, task = pair
        return _run_one(spec, task, vfs=vfs, jobs=jobs, lock_dir=lock_dir,
                        modules=modules, parent_token=parent_token, mgr=mgr)

    try:
        if parallel:
            n = max(1, min(int(jobs), len(parallel)))
            outcomes = pmap(parallel, _one, n, name="lgqm-src")
            for (spec, _task), res in zip(parallel, outcomes):
                results[_source_key(spec)] = (
                    (0, 0, str(res)) if isinstance(res, BaseException)
                    else res)
        for pair in serial:
            results[_source_key(pair[0])] = _one(pair)
    except KeyboardInterrupt:
        for task in run.tasks:
            task.cancel()
        raise

    lock_file = session.get[PathsComponent]().sources_lock
    table = load(lock_file)
    versions = {_source_key(s): int(s.get("_version") or 0) for s in specs}
    task_by_sid = {_source_key(s): t for s, t in zip(specs, run.tasks)}
    for spec in specs:
        sid = _source_key(spec)
        task = task_by_sid.get(sid)
        if sid in results and not (task is not None and task._deleted):
            err = results[sid][2]
            record(table, sid, versions.get(sid, 0), err is None)
    save(lock_file, table)
    for spec in specs:
        sid = _source_key(spec)
        task = task_by_sid.get(sid)
        if task is not None and task._deleted:
            continue
        r = results.get(sid)
        if r is not None and r[2] is None:
            write_index_if_missing(spec, vfs)

    failed = sorted(sid for sid, (_d, _m, e) in results.items()
                    if e is not None)
    _log.info("批量更新结束：成功 %d 失败 %d，用时 %.1fs%s",
              len(results) - len(failed), len(failed),
              time.monotonic() - t0,
              f"；失败源：{'、'.join(failed)}" if failed else "")


def start_update(specs: list[SourceSpec], *, vfs: VFS | str | Path,
                 jobs: int = 2,
                 lock_dir: Optional[Path] = None,
                 modules: Optional["ModuleRegistry"] = None,
                 parent_token: Optional[TokenLike] = None,
                 background: bool = False) -> SourceUpdateRun:
    """为每个源创建 ``kind=source`` 任务；可选后台执行并立即返回。

    CLI 用 ``background=False`` 阻塞取结果；网页用 ``background=True``
    立即返回任务引用，由后台协调器沿用原并行度 / 超时 / 锁表机制收尾。
    """
    if parent_token is None:
        raise RuntimeError("update_sources 缺少调用方 token（parent_token）")
    content_vfs = vfs if isinstance(vfs, VFS) else VFS(vfs)
    session = Session.current()
    mgr = session.get[TaskComponent]()
    ensure_root_index(content_vfs)
    tasks: list[Any] = []
    for spec in specs:
        sid = _source_key(spec)
        tasks.append(mgr.create("source", sid, title=f"更新 {sid}",
                                token=parent_token, render=True))
    run = SourceUpdateRun(tasks=tasks)

    def drive() -> None:
        try:
            _drive(run, list(specs), vfs=content_vfs, jobs=jobs,
                   lock_dir=lock_dir, modules=modules,
                   parent_token=parent_token)
        except BaseException as e:  # noqa: BLE001 —— 后台吞到 error 交调用方
            run.error = e
            if not isinstance(e, KeyboardInterrupt):
                _log.error("源更新协调失败：%s", e, exc_info=True)
                for task in tasks:
                    try:
                        task.cancel()
                    except Exception:
                        pass
        finally:
            run.done.set()

    if background:
        threading.Thread(target=drive, daemon=True,
                         name="source-update").start()
    else:
        drive()
        if run.error is not None:
            err = run.error
            run.error = None
            raise err
    return run


def update_sources(sources: list[SourceSpec],
                   content_dir_or_vfs: VFS | str | Path, *,
                   jobs: int = 2,
                   lock_dir: Optional[Path] = None,
                   modules: Optional["ModuleRegistry"] = None,
                   parent_token: Optional[TokenLike] = None,
                   ) -> dict[str, tuple[int, int, Optional[Exception | str]]]:
    """逐源更新并等待完成，返回 ``{源名: (目录数, 章节数, 原因)}``。"""
    if parent_token is None:
        raise RuntimeError("update_sources 缺少调用方 token（parent_token）")
    vfs = (content_dir_or_vfs if isinstance(content_dir_or_vfs, VFS)
           else VFS(content_dir_or_vfs))
    run = start_update(list(sources), vfs=vfs, jobs=jobs, lock_dir=lock_dir,
                       modules=modules, parent_token=parent_token,
                       background=False)
    return run.results


__all__ = [
    "DEFAULT_TAG", "SourceSelection", "SourceSetupError", "SourceUpdateRun",
    "select_sources", "overridden_sources", "parse_source_rules",
    "apply_override_rules", "unmatched_rule_targets", "source_specs",
    "start_update", "update_sources",
]
