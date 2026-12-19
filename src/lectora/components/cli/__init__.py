# -*- coding: utf-8 -*-
"""CLI 域组件：``CliComponent``（命令节点树）。

执行面（节点树、parser、命令、帮助渲染、退出码映射）全在本包内；
``lectora.cli`` 只保留引导（``-c`` / ``-D`` 剥离、Boot、Session）与异常兜底。

命令模块的导入是**CLI 节点树注册**（顺序即帮助里的命令顺序，漏一个命令就会
从树里消失）；Session 组件本身由 :class:`CliComponent` 的 ``dependencies``
声明并在入口显式注册时拉起。
"""
from __future__ import annotations

from .api import Cli
from .component import CLI_PERMISSIONS, CliComponent
from .help import print_help_topic
from .node import CommandNodeBase
from .parser import ROOT_HELP_BLOCKS, build_parser, set_pending_errors

# 导入即注册（顺序 = 命令顺序）。
from .commands import browse  # noqa: F401,E402
from .commands import export  # noqa: F401,E402
from .commands import sources  # noqa: F401,E402
from .commands import contributions  # noqa: F401,E402
from .commands import plugins  # noqa: F401,E402
from .commands import scripts  # noqa: F401,E402
from .commands import tokens  # noqa: F401,E402
from .commands import tasks  # noqa: F401,E402
from .commands import help as _help_command  # noqa: F401,E402

__all__ = [
    "CLI_PERMISSIONS", "Cli", "CliComponent", "CommandNodeBase",
    "ROOT_HELP_BLOCKS", "build_parser", "print_help_topic",
    "set_pending_errors",
]
