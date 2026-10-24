# -*- coding: utf-8 -*-
"""CLI 主入口：剥离保留参数 → AppConfig → Session → 派发 → 收尾。"""
from __future__ import annotations

import sys
from typing import Optional

from ..core.config import AppConfig
from ..core.console import err_console, get_logger
from ..core.session import Session, session_scope
from ..plugin.settings import set_cli_overrides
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

    # 旧命令名：只提示改名，不执行（也不读配置 / 不加载插件）。
    first = next((a for a in argv if not a.startswith("-")), None)
    if first == LEGACY_SOURCES_CMD:
        err_console.print(
            f"[red]`main.py {LEGACY_SOURCES_CMD}` 已改名为 "
            f"`main.py sources`。[/red]")
        err_console.print(
            "[dim]列出数据源：main.py sources list    "
            "更新数据源：main.py sources update[/dim]")
        sys.exit(2)

    # AppConfig 只构造一次：帮助文本（格式名列表）与命令执行共用同一份配置。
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
    # 首个裸 -- 之后的逐字尾段（None = 没写分隔符）：只有 scripts run 消费。
    args.reserved_tail = reserved.tail

    if config is None:
        err_console.print(f"[red]配置错误：{config_error}[/red]")
        sys.exit(2)

    # Session 拥有进程环境：日志立即配置，其余资源按调用栈懒加载。
    session = Session(
        config, args,
        load_plugins=config.snapshot.plugin.enabled and args.cmd != "plugins")

    # -cplugin:<ns>:<key>=<v>：本次运行的插件配置覆盖（不落盘），
    # 只影响插件侧读到的 ctx.settings；plugins config 读写的是文件本身。
    if reserved.plugin_settings:
        set_cli_overrides(reserved.plugin_settings)
        _log.debug("插件配置覆盖（本次运行）：%s", reserved.plugin_settings)
    _log.debug("config: root=%s data=%s content=%s log_level=%r log_file=%r",
               config.project_root, config.data_dir,
               config.snapshot.content, config.snapshot.log.level,
               config.snapshot.log.file)

    # 插件加载失败在派发前报错（懒加载属性，这里显式触发一次）
    try:
        session.registry
    except Exception as e:
        err_console.print(
            f"[red]插件加载失败：{type(e).__name__}: {e}[/red]")
        session.close()                  # 日志 handler 要 flush / 摘掉再退出
        sys.exit(2)

    try:
        with session_scope(session, global_fallback=True):
            args.func(session)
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
