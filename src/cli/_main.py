# -*- coding: utf-8 -*-
"""CLI 主入口：剥离 -c / --config / --no-plugins，装配 AppConfig，分派命令。"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from ..core.config import AppConfig
from ..core.console import err_console, get_logger, setup_logging
from ..security import configure_security_store
from ._overrides import (_extract_config_file, _extract_defines,
                         _extract_overrides)
from ._parser import LEGACY_SOURCES_CMD, PROJECT_ROOT, build_parser

_log = get_logger("cli")


def main(argv: Optional[list[str]] = None) -> None:
    if argv is None:
        argv = sys.argv[1:]

    # 1) 剥离 -cKEY=VALUE 与 -DKEY=VALUE（都独立于 argparse；-D 只收引导键）
    overrides, argv = _extract_overrides(list(argv))
    defines, argv = _extract_defines(argv)
    overrides = {**defines, **overrides}

    # 1.5) 剥离 --config FILE / --config=FILE
    config_file, argv = _extract_config_file(argv)

    # 1.6) 应急开关：--no-plugins 任意位置等价 -cplugin.enabled=false
    if "--no-plugins" in argv:
        argv = [a for a in argv if a != "--no-plugins"]
        overrides["plugin.enabled"] = "false"

    # 2) 旧命令名：只提示改名，不执行（也不读配置 / 不加载插件）。
    # 在 argparse 之前按「首个位置参数」拦下：sources 已是子命令式，旧名
    # 不再挂别名，若交给 argparse 只会得到 unrecognized 用法错误噪声。
    first = next((a for a in argv if not a.startswith("-")), None)
    if first == LEGACY_SOURCES_CMD:
        err_console.print(
            f"[red]`main.py {LEGACY_SOURCES_CMD}` 已改名为 "
            f"`main.py sources`。[/red]")
        err_console.print(
            "[dim]列出数据源：main.py sources list    "
            "更新数据源：main.py sources update[/dim]")
        sys.exit(2)

    # 2.5) 构造 AppConfig（一次）：-c / -D / --config 都在 argparse 之前
    # 剥离，所以帮助文本（格式名列表）与命令执行共用同一份配置。
    # 构造失败不立即退出：-h 仍应可用；执行命令前再报错。
    config: Optional[AppConfig] = None
    config_error: Optional[ValueError] = None
    try:
        config = AppConfig(root=PROJECT_ROOT, overrides=overrides,
                           config_file=config_file)
    except ValueError as e:
        config_error = e

    # 2.6) 解析命令行
    parser = build_parser(config)
    args = parser.parse_args(argv)
    args.config_overrides = overrides
    args.config_file = config_file

    # 3) 配置错误在这里才退出（帮助已能正常显示）
    if config is None:
        err_console.print(f"[red]配置错误：{config_error}[/red]")
        sys.exit(2)

    # 3.5) 根据配置初始化日志
    setup_logging(config.log_level, config.log_file, config.log_stream)
    _log.debug("config: root=%s data=%s content=%s log_level=%r log_file=%r",
               config.project_root, config.data_dir, config.content_dir,
               config.log_level, config.log_file)

    # 3.6) persistent token 落盘位置（data/lock/tokens.json）：
    # 只有 persistent 类 token 会写入，runtime / ephemeral / ROOT 不落盘。
    configure_security_store(config.lock_dir / "tokens.json")
    _log.debug("security store: %s", config.lock_dir / "tokens.json")

    # 4) 加载插件（可禁用；plugins 子命令只读诊断，不加载）
    if config.plugin_enabled and args.cmd != "plugins":
        try:
            from ..plugin import load_plugins
            config.plugin_registry = load_plugins(config)
        except Exception as e:
            err_console.print(
                f"[red]插件加载失败：{type(e).__name__}: {e}[/red]")
            sys.exit(2)

    # 5) 执行命令
    try:
        args.func(args, config)
    except KeyboardInterrupt:
        err_console.print("\n[yellow]已中断。[/yellow]")
        sys.exit(130)
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:
            pass
        sys.exit(0)
    except ValueError as e:
        err_console.print(f"[red]配置错误：{e}[/red]")
        sys.exit(2)


__all__ = ["main"]