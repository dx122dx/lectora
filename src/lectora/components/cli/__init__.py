# -*- coding: utf-8 -*-
"""CLI 域组件：``session.cli``。

执行面（解析器、命令、帮助渲染、退出码映射）全在本包内；``lectora.cli``
只保留引导（``-c`` / ``-D`` 剥离、Boot、Session）与异常兜底。

本包同时导入 ``session.cli`` 的装配依赖：parser 的默认值读 ``config``，
``security`` 的持久化路径来自 ``paths``。``from lectora.components import
cli`` 之后即可直接创建 Session 并访问 ``session.cli``。
"""
from __future__ import annotations

from lectora.components.config.component import ConfigComponent  # noqa: F401
from lectora.components.paths.component import PathsComponent  # noqa: F401
from lectora.components.security import SecurityComponent  # noqa: F401

from .api import COMMANDS, Cli
from .component import CLI_PERMISSIONS, CliComponent, CliParams
from .help import print_help_topic
from .parser import build_parser, set_pending_errors

__all__ = [
    "COMMANDS", "Cli", "CLI_PERMISSIONS", "CliComponent", "CliParams",
    "build_parser", "print_help_topic", "set_pending_errors",
]
