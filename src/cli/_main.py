# -*- coding: utf-8 -*-
"""CLI 主入口：剥离保留参数 → AppConfig → Session → 派发 → 收尾。"""
from __future__ import annotations

import sys
from typing import Any, Optional

from ..core.config import AppConfig, ConfigError
from ..core.console import err_console, get_logger
from ..core.session import Session, session_scope
from ..plugin.settings import set_cli_overrides
from ..resource.types import ResourceError
from ._errors import exit_for_code, fail
from ._exit import Exit
from ._parser import LEGACY_SOURCES_CMD, PROJECT_ROOT, build_parser
from ._reserved import extract_reserved

_log = get_logger("cli")


def _needs_plugins(args: Any) -> bool:
    """该命令是否需要加载插件代码（表驱动，别在调用点硬编码）。"""
    cmd = str(getattr(args, "cmd", "") or "")
    if cmd in ("plugins", "tokens", "tasks", "help"):
        return False
    if cmd == "contributions":
        layer = str(getattr(args, "layer", "all") or "all")
        action = str(getattr(args, "contributions_cmd", "") or "")
        return not (layer == "dynamic" or action in ("remove", "path"))
    return True


def _set_pending_errors(parser: Any, errors: list[str]) -> None:
    """把启动期错误注入根与全部子 parser（含嵌套）。"""
    parser.pending_errors = list(errors)
    for action in getattr(parser, "_actions", ()):
        choices = getattr(action, "choices", None)
        if isinstance(choices, dict):
            for child in choices.values():
                _set_pending_errors(child, errors)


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
        sys.exit(int(Exit.USAGE))

    # 配置先于 parser：帮助里的格式列表 / 默认值来自它。构造失败不立即退出，
    # 把错误注入 parser，让 -h / help / argparse 错误都能同时看到。
    config: Optional[AppConfig] = None
    config_error: Optional[BaseException] = None
    try:
        config = AppConfig(root=PROJECT_ROOT, overrides=overrides,
                           config_file=config_file)
    except (ValueError, OSError) as e:
        config_error = e

    parser = build_parser(config)
    if config_error is not None:
        _set_pending_errors(parser, [f"配置错误：{config_error}"])
    args = parser.parse_args(argv)
    # 首个裸 -- 之后的逐字尾段（None = 没写分隔符）：只有 scripts run 消费。
    args.reserved_tail = reserved.tail

    # help 不需要 Session；配置错误时只告警，帮助仍然可用。
    if str(getattr(args, "cmd", "") or "") == "help":
        from ._help import print_help_topic
        print_help_topic(parser, getattr(args, "topic", None))
        return

    if config is None:
        fail(Exit.CONFIG, f"配置错误：{config_error}")

    # Session 拥有进程环境：日志立即配置，其余资源按调用栈懒加载。
    session = Session(
        config, args,
        load_plugins=(config.snapshot.plugin.enabled and _needs_plugins(args)))

    # -cplugin:<ns>:<key>=<v>：本次运行的插件配置覆盖（不落盘），
    # 只影响插件侧读到的 ctx.settings；plugins config 读写的是文件本身。
    if reserved.plugin_settings:
        set_cli_overrides(reserved.plugin_settings)
        _log.debug("插件配置覆盖（本次运行）：%s", reserved.plugin_settings)
    _log.debug("config: root=%s data=%s content=%s log_level=%r log_file=%r",
               config.project_root, config.data_dir,
               config.snapshot.content, config.snapshot.log.level,
               config.snapshot.log.file)

    # 插件加载失败在派发前报错（懒加载属性，这里显式触发一次）。
    if _needs_plugins(args):
        try:
            session.registry
        except Exception as e:  # noqa: BLE001 —— 启动期统一转依赖错误
            err_console.print(
                f"[red]插件加载失败：{type(e).__name__}: {e}[/red]")
            session.close()              # 日志 handler 要 flush / 摘掉再退出
            sys.exit(int(Exit.DEPENDENCY))

    try:
        with session_scope(session, global_fallback=True):
            args.func(session)
    except KeyboardInterrupt:
        err_console.print("\n[yellow]已中断。[/yellow]")
        sys.exit(int(Exit.INTERRUPT))
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:
            pass
        sys.exit(int(Exit.OK))
    except ConfigError as e:
        fail(Exit.CONFIG, f"配置错误：{e}")
    except ResourceError as e:
        fail(exit_for_code(getattr(e, "code", "")), str(e))
    except ValueError as e:
        fail(Exit.FAIL, f"{type(e).__name__}: {e}",
             detail="加 -clog.level=DEBUG 可看完整堆栈")
    except Exception as e:  # noqa: BLE001 —— CLI 顶层兜底，避免裸 traceback
        fail(Exit.FAIL, f"{type(e).__name__}: {e}",
             detail="加 -clog.level=DEBUG 可看完整堆栈")


__all__ = ["main"]
