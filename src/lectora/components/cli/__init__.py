# -*- coding: utf-8 -*-
"""CLI 域：``CliComponent``（命令节点树）。

执行面（节点树、parser、命令、帮助渲染、退出码映射）全在本包内；
``lectora.cli`` 只保留引导（``-c`` / ``-D`` 剥离、Boot、Session）与异常兜底。
组件声明与命令注册在 :mod:`.component`。
"""
from __future__ import annotations

from .api import Cli
from .help import print_help_topic
from .node import CommandNodeBase
from .parser import ROOT_HELP_BLOCKS, build_parser, set_pending_errors

__all__ = [
    "Cli", "CommandNodeBase",
    "ROOT_HELP_BLOCKS", "build_parser", "print_help_topic",
    "set_pending_errors",
]
