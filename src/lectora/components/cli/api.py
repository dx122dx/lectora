# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``session.get[CliComponent]()``：命令树根节点。

对外只有一个入口 :meth:`Cli.run`：建 parser（由节点树生成）、解析 argv、注入
``--`` 尾段，然后交给 :meth:`CommandNodeBase.run` 逐级下钻。parser 每次重建，
不缓存——节点树本身在构造期建好，重建的只是 argparse 对象。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional, Sequence

from lectora.components.config.component import ConfigComponent
from lectora.core.session import SessionBound
from lectora.utils.argv import split_terminator

from .node import CommandNodeBase
from .parser import ROOT_HELP_BLOCKS, build_parser

if TYPE_CHECKING:
    from lectora.components.security import TokenLike

    from .help import RichArgumentParser


class Cli(SessionBound, CommandNodeBase):
    """命令树根：``dest="cmd"``，身份由组件装配时注入。"""

    dest = "cmd"
    help_blocks = ROOT_HELP_BLOCKS

    def __init__(self, token: "TokenLike | None" = None) -> None:
        super().__init__(parent=None)
        self._own_token = token
        self._parser: Optional["RichArgumentParser"] = None
        self._plugin_commands_installed = False
        self._plugin_command_nodes: dict[str, CommandNodeBase] = {}

    def _install_plugin_commands(self) -> None:
        """把插件命令以占位节点挂到根树；只读 manifest，不 import 插件代码。"""
        if self._plugin_commands_installed:
            return
        self._plugin_commands_installed = True
        from lectora.utils.console import get_logger

        from lectora.components.plugin.component import PluginViewComponent

        from .plugin_commands import PluginCommandNode, discover_plugin_commands

        log = get_logger("cli.plugin_commands")
        config = self.session.get[ConfigComponent]()
        if config.snapshot.plugin.enabled:
            from lectora.components.contribution.component import \
                ContributionsComponent

            view = self.session.get[PluginViewComponent]()
            contributions = self.session.get[ContributionsComponent]()
            from .help import help_topic_names
            from .parser import build_parser

            reserved = ({node.name for node in self.children}
                        | help_topic_names(build_parser(config, root=self))
                        | {"update"})
            specs, issues = discover_plugin_commands(
                view, reserved, contributions=contributions)
            for issue in issues:
                log.warning(issue)
            for spec in specs:
                node = PluginCommandNode(self, spec)
                self.children.append(node)
                self._plugin_command_nodes[spec.name] = node

    def run(self, argv: Sequence[str]) -> None:  # type: ignore[override]
        """解析 ``argv`` 并派发。

        ``argv`` 是剥完保留参数（``-c`` / ``-D``）的 token 流；``--`` 之后按原样
        留在流里交给 argparse，尾段另外注入 Namespace 供 ``scripts run`` 使用。
        """
        self._install_plugin_commands()
        if argv:
            plugin_node = self._plugin_command_nodes.get(argv[0])
            if plugin_node is not None:
                import argparse

                _, tail = split_terminator(argv)
                plugin_node.run(argparse.Namespace(
                    plugin_argv=list(argv[1:]), reserved_tail=tail))
                return
        _, tail = split_terminator(argv)
        parser = build_parser(
            self.session.get[ConfigComponent](), root=self)
        self._parser = parser
        args = parser.parse_args(argv)
        args.reserved_tail = tail
        super().run(args)


__all__ = ["Cli"]
