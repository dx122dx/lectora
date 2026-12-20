# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""sources 命令节点：``list`` / ``info`` / ``update``。

三个子命令共用同一套前置（读配置、应用覆盖表、按 NAME / 标签 / 到期 / 失败上限
筛选），前置放在容器节点上供子节点调用；顶层 ``update`` 是旧名，由入口在
argparse 之前拦下（只提示、不执行）。
"""
from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING, cast

from lectora.components.catalog import SourceInfo, UpdatePolicy
from lectora.components.content.component import LibraryComponent
from lectora.components.module.component import ModulesComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.pipeline.source import SourceSpec
from lectora.components.pipeline.source_update import (SourceSetupError,
                                                        apply_override_rules,
                                                        select_sources,
                                                        source_specs,
                                                        unmatched_rule_targets,
                                                        update_sources)
from lectora.components.pipeline.component import PipelineComponent
from lectora.components.security import TokenLike
from lectora.core.session import Session
from lectora.utils.console import (console, err_console, get_logger,
                                   tree_marker)

from ..api import Cli
from ..component import CLI_PERMISSIONS
from ..errors import fail
from ..exit import Exit
from ..node import CommandNodeBase
from ..overrides import OVERRIDE_HELP, _override_type, cli_rules

if TYPE_CHECKING:
    from lectora.components.config import AppConfig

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
        console.print(f"[cyan]{tree_marker()} {s.name or s.id}[/cyan]")
        console.print(_info_text(s))
        return
    from ..render import emit_sections
    emit_sections(
        "数据源详情",
        [(s.name or s.id, _info_text(s)) for s in sources],
        toc_hint=lambda _name, i: f"main.py sources info {sources[i - 1].qualified_name}")


def _run_update(session: Session, token: TokenLike,
                args: argparse.Namespace,
                todo: list[SourceInfo], all_sources: list[SourceInfo],
                jobs: int) -> tuple[int, int]:
    """真正更新：override → 共享更新编排 → 汇总打印。

    返回 ``(成功数, 总数)``，由调用方决定退出码（部分失败 6 / 全失败 1）。
    """
    # --override：命令行层（类别由命令上下文补；只作用于本次更新的源）
    rules = cli_rules(list(getattr(args, "override", None) or []), "source")
    if rules:
        for rule in unmatched_rule_targets(rules, todo):
            err_console.print(
                f"[yellow]提示：--override 未作用于本次更新的任何源："
                f"{rule.text}[/yellow]")
        todo = apply_override_rules(
            todo, all_sources, rules,
            warn=session.get[PipelineComponent]().warn)

    src_dicts: list[SourceSpec] = source_specs(todo)

    console.print(
        f"[cyan]正在更新 {len(src_dicts)} 个源"
        f"（并行度 {jobs}）…[/cyan]")

    try:
        results = update_sources(
            src_dicts, session.get[LibraryComponent]().vfs,
            jobs=jobs,
            lock_dir=session.get[PathsComponent]().lock_dir,
            modules=session.get[ModulesComponent](),
            parent_token=token,
        )
    except KeyboardInterrupt:
        err_console.print("\n[yellow]  ⊘ 已中断[/yellow]")
        raise

    ok = 0
    for s in src_dicts:
        n_dir, n_md, err = results.get(s["id"], (0, 0, "未运行"))
        if err is not None:
            err_console.print(
                f"  [red]✘ {s['id']} 更新失败: {err}[/red]")
            continue
        console.print(
            f"  [green]✔ {s['id']}：{n_dir} 目录、{n_md} 篇章节[/green]")
        ok += 1

    lib2 = session.get[LibraryComponent]()
    total = len(lib2.collect([{"path": "", "kind": "dir"}]))
    console.print(
        f"[bold]更新完成（{ok}/{len(src_dicts)}）："
        f"content/ 共 {total} 篇章节。[/bold]")
    return ok, len(src_dicts)


def _add_filters(parser: argparse.ArgumentParser) -> None:
    """三个子命令共用的筛选：NAME / 标签 / 到期 / 连续失败上限。"""
    parser.add_argument("names", nargs="*", metavar="[NS:]SOURCE",
                        help="目标源（裸名 / ns:name）；省略 = 不按名字筛")
    parser.add_argument(
        "-t", "--tag", action="append", nargs="?", const="builtin:default",
        dest="tag", metavar="[TAG]",
        help="按标签选集：-t=a,b 命中 a 或 b；多个 -t 同时满足；"
             "不带值 = builtin:default（给值请写 -t=X，避免吞掉 NAME）")
    parser.add_argument("--out-of-date", action="store_true",
                        help="只保留到期的源（按 update_policy 与锁记录判定）")
    parser.add_argument("-f", "--force", action="store_true",
                        help="忽略连续失败上限（不改变到期判定）")


@Cli.register("sources", help="查看 / 更新数据源",
              description="查看数据源配置，或更新内容（update 会触网 / 写盘）。")
class SourcesCommandNode(CommandNodeBase):
    dest = "sources_cmd"
    exit_hints = ("0 成功/no-op · 2 用法 · 3 配置 · 4 源不存在 · "
                  "6 部分失败 · 1 全部失败 · 130 中断")

    def prepared(self, args: argparse.Namespace, *, update: bool = False
                 ) -> tuple[list[SourceInfo], list[SourceInfo],
                            list[SourceInfo], list[SourceInfo]]:
        """读配置 → 覆盖表 → 筛选；返回 ``(全部源, 目标, 失败超限, 未到期)``。

        NAME 未命中在这里按退出码 4 终止（三个子命令口径一致）。
        """
        try:
            sel = select_sources(
                names=list(getattr(args, "names", None) or []),
                tags=getattr(args, "tag", None),
                out_of_date=bool(getattr(args, "out_of_date", False)),
                force=bool(getattr(args, "force", False)),
                update=update)
        except SourceSetupError as e:
            fail(Exit.CONFIG, e.message, detail=e.detail)

        _show_missing(sel.missing)
        if sel.missing:
            if update:
                err_console.print(
                    f"[dim]可用: "
                    f"{', '.join(s.qualified_name for s in sel.all_sources)}"
                    f"[/dim]")
            sys.exit(int(Exit.NOT_FOUND))
        return sel.all_sources, sel.targets, sel.blocked, sel.stale


@SourcesCommandNode.register("list", help="列出数据源（可按 NAME / 标签 / 到期筛）")
class SourcesListCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        _add_filters(parser)

    def run(self, args: argparse.Namespace) -> None:
        parent = cast(SourcesCommandNode, self.parent)
        _sources, todo, _blocked, _stale = parent.prepared(args)
        if not todo:
            console.print("[dim]（无匹配的数据源）[/dim]")
        else:
            _show_list(todo)


@SourcesCommandNode.register("info", help="显示源详情（省略 NAME = 全部）")
class SourcesInfoCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        _add_filters(parser)

    def run(self, args: argparse.Namespace) -> None:
        parent = cast(SourcesCommandNode, self.parent)
        _sources, todo, _blocked, _stale = parent.prepared(args)
        _show_info(todo)


@SourcesCommandNode.register("update", permissions=CLI_PERMISSIONS,
                             help="真正更新数据源（会触网 / 写盘）")
class SourcesUpdateCommandNode(CommandNodeBase):
    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        _add_filters(parser)
        parser.add_argument("-j", "--jobs", type=int, default=None,
                            help="并行度（默认 2）")
        parser.add_argument(
            "--override", action="append", default=[],
            metavar="[category/]NAME[@MODS]$PATH=VALUE", type=_override_type,
            help=OVERRIDE_HELP,
        )

    def run(self, args: argparse.Namespace) -> None:
        log = get_logger("cli.sources")
        log.debug("sources update names=%s jobs=%s override=%s",
                  getattr(args, "names", None), getattr(args, "jobs", None),
                  getattr(args, "override", None))
        parent = cast(SourcesCommandNode, self.parent)
        sources, todo, blocked, stale = parent.prepared(args, update=True)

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
        ok, total = _run_update(self.session, self._token, args, todo, sources,
                                2 if jobs is None else int(jobs))
        if ok == total:
            return
        sys.exit(int(Exit.PARTIAL if ok else Exit.FAIL))


__all__ = ["SourcesCommandNode", "SourcesInfoCommandNode",
           "SourcesListCommandNode", "SourcesUpdateCommandNode"]
