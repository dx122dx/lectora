# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""help 命令节点：命令帮助 / 主题小节。"""
from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from ..api import Cli
from ..errors import fail
from ..exit import Exit
from ..help import print_help_topic
from ..node import CommandNodeBase

if TYPE_CHECKING:
    from lectora.components.config import AppConfig


@Cli.register("help", help="显示帮助（命令名 / 主题 slug）",
              description="不写 TOPIC 显示根帮助；写命令名显示该命令帮助；"
                          "写配置/退出码等 slug 显示根帮助的对应小节。")
class HelpCommandNode(CommandNodeBase):
    exit_hints = "0 成功 · 2 未知主题"

    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: "AppConfig | None" = None) -> None:
        parser.add_argument("topic", nargs="?", default=None, metavar="TOPIC",
                            help="命令名或主题 slug（见根帮助末尾目录）")

    def run(self, args: argparse.Namespace) -> None:
        parser = self.root._parser
        if parser is None:
            fail(Exit.USAGE, "帮助上下文缺失：请经 cli.run() 调用")
        topic = getattr(args, "topic", None)
        from ..plugin_commands import PluginCommandNode

        if topic:
            for node in self.root.children:
                if (isinstance(node, PluginCommandNode)
                        and node.name == topic):
                    node.show_help()
                    return
        print_help_topic(parser, topic)


__all__ = ["HelpCommandNode"]
