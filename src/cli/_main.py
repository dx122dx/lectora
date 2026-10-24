# -*- coding: utf-8 -*-
"""CLI 主入口：剥离保留参数（-c / -D / --config / --no-plugins），
装配 AppConfig，分派命令。"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from ..core.config import AppConfig
from ..core.console import err_console, get_logger, setup_logging
from ..plugin.settings import set_cli_overrides
from ..security import configure_security_store
from ._parser import LEGACY_SOURCES_CMD, PROJECT_ROOT, build_parser
from ._reserved import extract_reserved

_log = get_logger("cli")


def main(argv: Optional[list[str]] = None) -> None:
    if argv is None:
        argv = sys.argv[1:]

    # 保留参数统一剥离（-c / -D / --config / --no-plugins 都独立于 argparse，
    # -D 只收引导键）。首个裸 -- 之后的 token 原样保留 —— 见 cli/_reserved.py。
    reserved = extract_reserved(list(argv))
    overrides = {**reserved.defines, **reserved.overrides}
    config_file = reserved.config_file
    argv = reserved.argv

    # 旧命令名：只提示改名，不执行（也不读配置 / 不加载插件）。必须在 argparse
    # 之前按「首个位置参数」拦下 —— 旧名不挂别名，交给 argparse 只会得到一屏
    # unrecognized 噪声。
    first = next((a for a in argv if not a.startswith("-")), None)
    if first == LEGACY_SOURCES_CMD:
        err_console.print(
            f"[red]`main.py {LEGACY_SOURCES_CMD}` 已改名为 "
            f"`main.py sources`。[/red]")
        err_console.print(
            "[dim]列出数据源：main.py sources list    "
            "更新数据源：main.py sources update[/dim]")
        sys.exit(2)

    # AppConfig 只构造一次：-c / -D / --config 都在 argparse 之前剥离，所以
    # 帮助文本（格式名列表）与命令执行共用同一份配置。
    # 构造失败不立即退出：-h 仍应可用，执行命令前再报错。
    config: Optional[AppConfig] = None
    config_error: Optional[ValueError] = None
    try:
        config = AppConfig(root=PROJECT_ROOT, overrides=overrides,
                           config_file=config_file)
    except ValueError as e:
        config_error = e

    parser = build_parser(config)
    args = parser.parse_args(argv)
    args.config_overrides = overrides
    args.config_file = config_file
    # 插件注册表是运行期对象，由本函数加载后随 args 交给命令侧
    args.plugin_registry = None
    # 首个裸 -- 之后的逐字尾段（None = 没写分隔符）：只有 scripts run 消费，
    # 其余命令由 argparse 按既有 -- 语义处理（尾段已在 argv 里）。
    args.reserved_tail = reserved.tail

    # 配置错误在这里才退出（帮助已能正常显示）
    if config is None:
        err_console.print(f"[red]配置错误：{config_error}[/red]")
        sys.exit(2)

    setup_logging(config.snapshot.log.level, config.snapshot.log.file,
                  config.snapshot.log.stream)

    # -cplugin:<ns>:<key>=<v>：本次运行的插件配置覆盖（不落盘），
    # 只影响插件侧读到的 ctx.settings；plugins config 读写的是文件本身。
    if reserved.plugin_settings:
        set_cli_overrides(reserved.plugin_settings)
        _log.debug("插件配置覆盖（本次运行）：%s", reserved.plugin_settings)
    _log.debug("config: root=%s data=%s content=%s log_level=%r log_file=%r",
               config.project_root, config.data_dir,
               config.snapshot.content, config.snapshot.log.level,
               config.snapshot.log.file)

    # persistent token 落盘位置（data/lock/tokens.json）：只有 persistent 类会
    # 写入，runtime / ephemeral / ROOT 不落盘。
    lock_file = config.data_dir / "lock" / "tokens.json"
    configure_security_store(lock_file)
    _log.debug("security store: %s", lock_file)

    # 加载插件（可禁用；plugins 子命令只读诊断，不加载）
    if config.snapshot.plugin.enabled and args.cmd != "plugins":
        try:
            from ..plugin import load_plugins
            args.plugin_registry = load_plugins(config)
        except Exception as e:
            err_console.print(
                f"[red]插件加载失败：{type(e).__name__}: {e}[/red]")
            sys.exit(2)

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