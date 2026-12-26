# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""browse 命令：由 webview 宿主插件贡献。"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from lectora.components.plugin.component import PluginRegistryComponent
from lectora.components.cli.node import CommandNodeBase
from lectora.utils.console import get_logger

from .server import serve
from .settings import load_settings

if TYPE_CHECKING:
    from lectora.components.config import AppConfig


class BrowseCommand(CommandNodeBase):
    """启动本地 Web 阅读器（HTTP 服务与路由全部由本插件提供）。"""

    permissions = ("*://**",)
    exit_hints = "0 成功 · 1 启动/运行失败 · 130 中断"

    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: Optional["AppConfig"] = None) -> None:
        settings = load_settings(self.session)
        parser.add_argument(
            "--host", default=None,
            help=f"监听地址（默认 {settings.host}，可在插件配置修改）")
        parser.add_argument(
            "--port", type=int, default=None,
            help=f"监听端口（默认 {settings.port}，可在插件配置修改）")
        parser.add_argument(
            "-o", "--output", default=None,
            help="导出任务完成后额外复制的目录")
        parser.add_argument("--open", action="store_true",
                            help="启动后自动打开浏览器")

    def run(self, args: argparse.Namespace) -> None:
        session = self.session
        settings = load_settings(session)
        log = get_logger("webview.browse")
        log.debug("browse host=%r port=%r output=%r open=%s",
                  args.host, args.port, args.output, args.open)
        # 在开始接受 HTTP 请求前完成插件激活与页面贡献装配
        from lectora.core.session import SessionError

        try:
            session.get[PluginRegistryComponent]()
        except SessionError as e:
            raise RuntimeError(f"插件系统不可用：{e}") from e
        output: Optional[Path] = (Path(args.output).expanduser().resolve()
                                  if args.output else None)
        serve(session, self._token, settings, host=args.host, port=args.port,
              open_browser=bool(args.open), output_dir=output)


BROWSE_COMMAND = BrowseCommand

__all__ = ["BROWSE_COMMAND", "BrowseCommand"]
