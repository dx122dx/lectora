# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件 CLI 命令：manifest 发现 + 选中后按需激活。

命令名与摘要来自 ``plugin.json`` 的 ``provides.commands``，顶层帮助不 import
插件代码；只有真正执行该命令（或请求它的详细帮助）时才激活所属插件并导入
处理类。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from lectora.components.config.component import ConfigComponent
from lectora.components.cli.kinds import COMMAND_KIND
from lectora.components.contribution.component import ContributionsComponent
from lectora.components.contribution.registry import Contributions
from lectora.components.plugin.declarations import raw_declarations_of
from lectora.components.plugin.loader import activate_plugin
from lectora.components.plugin.manifest import satisfies_version
from lectora.components.plugin.component import PluginViewComponent
from lectora.utils.console import get_logger

from .help import RichArgumentParser
from .node import CommandNodeBase

if TYPE_CHECKING:
    from lectora.components.config import AppConfig
    from lectora.components.plugin.view import PluginInfo, PluginView

_log = get_logger("cli.plugin_commands")


def _requires_ready(info: "PluginInfo",
                    by_id: dict[str, "PluginInfo"]) -> bool:
    """插件依赖闭包是否静态可用（存在 / 启用 / 版本满足）。"""
    manifest = info.manifest
    if manifest is None:
        return False
    for dep_id, spec in manifest.requires.items():
        dep = by_id.get(dep_id)
        if dep is None or dep.manifest is None or not dep.enabled:
            return False
        if not satisfies_version(dep.manifest.version, spec):
            return False
    return True


def _command_eligible(info: "PluginInfo", view: "PluginView",
                      by_id: dict[str, "PluginInfo"]) -> bool:
    """未受信 / 依赖不可用的插件不得挤掉健康插件的同名命令。"""
    if info.error or info.manifest is None or not info.manifest.enabled:
        return False
    if not view.is_trusted(info) or info.deps_missing:
        return False
    return _requires_ready(info, by_id)


@dataclass(frozen=True)
class PluginCommandSpec:
    """manifest 里的一条命令声明（不含实现类）。"""

    name: str
    plugin_id: str
    help: str
    description: str


def discover_plugin_commands(view: "PluginView",
                             reserved: set[str], *,
                             contributions: Optional[Contributions] = None
                             ) -> tuple[list[PluginCommandSpec], list[str]]:
    """从 manifest 列出插件命令；冲突项整体剔除并返回原因。"""
    if contributions is None:
        from lectora.components.contribution.builtins import \
            register_builtin_kinds

        contributions = Contributions()
        register_builtin_kinds(contributions)
    infos = view.infos()
    by_id = {info.manifest.id: info for info in infos
             if info.manifest is not None and not info.conflict}
    grouped: dict[str, list[tuple[PluginCommandSpec, bool]]] = {}
    for info in infos:
        manifest = info.manifest
        if info.error or manifest is None or not manifest.enabled:
            continue
        eligible = _command_eligible(info, view, by_id)
        for decl in raw_declarations_of(manifest.provides, contributions,
                                        COMMAND_KIND.id):
            spec = PluginCommandSpec(
                name=decl.id,
                plugin_id=manifest.id,
                help=str(decl.extra.get("help") or "").strip(),
                description=str(decl.extra.get("description") or "").strip(),
            )
            grouped.setdefault(spec.name, []).append((spec, eligible))

    out: list[PluginCommandSpec] = []
    issues: list[str] = []
    for name, entries in grouped.items():
        specs = [s for s, _ok in entries]
        if name in reserved:
            issues.append(
                f"插件命令 {name!r} 与内置命令/帮助主题冲突，已忽略"
                f"（来自 {', '.join(s.plugin_id for s in specs)}）")
            continue
        ready = [s for s, ok in entries if ok]
        if len(ready) > 1:
            issues.append(
                f"插件命令 {name!r} 被多个插件声明，已忽略"
                f"（{', '.join(s.plugin_id for s in ready)}）")
            continue
        if len(ready) == 1:
            out.append(ready[0])
            continue
        if len(specs) > 1:
            issues.append(
                f"插件命令 {name!r} 被多个插件声明，已忽略"
                f"（{', '.join(s.plugin_id for s in specs)}）")
            continue
        out.append(specs[0])
    return out, issues


class PluginCommandNode(CommandNodeBase):
    """命令树占位节点：只捕获参数，选中后才激活插件并构建真实节点。"""

    plugin_command = True
    defer_help = True

    def __init__(self, parent: CommandNodeBase, spec: PluginCommandSpec) -> None:
        super().__init__(parent)
        self.spec: PluginCommandSpec = spec
        self.name = spec.name
        self.help = spec.help
        self.description = spec.description

    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: Optional["AppConfig"] = None) -> None:
        parser.add_argument("plugin_argv", nargs=argparse.REMAINDER,
                            help=argparse.SUPPRESS)

    def run(self, args: argparse.Namespace) -> None:
        activate_plugin(
            self.session.get[PluginViewComponent](), self.spec.plugin_id,
            session=self.session)
        contributions = self.session.get[ContributionsComponent]()
        contribution = contributions.resolve(
            COMMAND_KIND.id, f"{self.spec.plugin_id}:{self.spec.name}")
        handler_cls = contribution.data
        if not (isinstance(handler_cls, type)
                and issubclass(handler_cls, CommandNodeBase)):
            raise RuntimeError(
                f"插件命令 {self.spec.name} 的处理类必须继承 CommandNodeBase")

        handler = handler_cls(parent=self.parent)
        handler.name = self.name
        handler.help = self.help
        handler.description = self.description

        config = self.session.get[ConfigComponent]()
        parser = RichArgumentParser(
            prog=f"main.py {self.name}",
            description=self.description or self.help,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        handler.build_parser(parser, config)
        tokens = list(getattr(args, "plugin_argv", None) or [])
        args2 = parser.parse_args(tokens)
        args2.reserved_tail = getattr(args, "reserved_tail", None)
        handler.run(args2)

    def show_help(self) -> None:
        """``main.py help <插件命令>``：经激活链路打印真实选项帮助。"""
        try:
            self.run(argparse.Namespace(plugin_argv=["--help"],
                                        reserved_tail=None))
        except SystemExit as e:
            if e.code not in (0, None):
                raise


__all__ = ["PluginCommandNode", "PluginCommandSpec", "discover_plugin_commands"]
