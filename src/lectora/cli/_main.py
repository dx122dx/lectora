# -*- coding: utf-8 -*-
"""CLI 主入口：剥离保留参数 → Boot → Session → parser → 授予身份 → 派发。"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Callable, Literal, Optional, Tuple

from lectora.components.config import ConfigError, render_problems
from lectora.components.config.component import ConfigParams
from lectora.core.bootstrap import Boot, ComponentParams, load_boot
from lectora.utils.console import err_console, get_logger
from lectora.core.session import Session, session_scope
from lectora.components.plugin.view import PluginViewParams
from lectora.components.resource.permissions import APP_PERMISSIONS, CLI_PERMISSIONS
from lectora.components.resource.types import ResourceError
from lectora.components.security import Token, TokenKind
from ._errors import exit_for_code, fail
from ._exit import Exit
from ._parser import LEGACY_SOURCES_CMD, PROJECT_ROOT, build_parser
from ._reserved import ReservedArgs, extract_reserved

_log = get_logger("cli")

#: 入口授予的身份种类；``None`` = 这条命令不需要任何身份。
Grant = Optional[Literal["cli", "app"]]

#: 命令 → 授予身份。身份由**入口**决定：命令自己既不选择也不派生，
#: 只收到一枚 ``token``（缺项由 test_cli_smoke 的覆盖性用例守住）。
_GRANTS: dict[str, Callable[["argparse.Namespace"], Grant]] = {
    "browse": lambda _a: "cli",
    "list": lambda _a: "app",
    "read": lambda _a: "app",
    "export": lambda _a: "app",
    "sources": lambda a: (
        "cli" if str(getattr(a, "sources_cmd", "")) == "update" else None),
    "contributions": lambda _a: "cli",
    "scripts": lambda _a: "cli",
    "tokens": lambda _a: "cli",
    "plugins": lambda _a: None,
    "tasks": lambda _a: None,
    "help": lambda _a: None,
}


def _grant_for(args: Any) -> Grant:
    """按命令取授予身份；表里没有 = 编程错误（新命令必须显式声明）。"""
    cmd = str(getattr(args, "cmd", "") or "")
    rule = _GRANTS.get(cmd)
    if rule is None:
        raise RuntimeError(f"命令 {cmd!r} 未在 _GRANTS 里声明授予身份")
    return rule(args)


def build_boot(reserved: ReservedArgs) -> Boot:
    """``-D`` 键 → :class:`Boot`；非法值按配置错误终止（一次看全）。"""
    boot = load_boot(reserved.defines, default_root=PROJECT_ROOT)
    if boot.problems:
        raise ConfigError(render_problems(boot.problems, strict=True,
                                          title="启动参数错误。", prefix="-D"))
    return boot


def startup_tokens(session: Session) -> Tuple[Token, Token]:
    """``ROOT → cli → app``。

    ROOT 交给 Session 持有（``set_root_token``）：声明了 ``@acquire_token``
    的组件在装配时按自己的权限需求从它派生，占位符身份不再由入口预先派生。
    """
    sec = session.security
    root = sec.take_root()
    session.set_root_token(root)
    cli_token = sec.derive(root, CLI_PERMISSIONS, kind=TokenKind.RUNTIME,
                           prefix="cli", note="internal:cli")
    app_token = sec.derive(cli_token, APP_PERMISSIONS, kind=TokenKind.RUNTIME,
                           prefix="app", note="internal:app")
    return cli_token, app_token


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

    # 保留参数统一剥离（-c / -D 都独立于 argparse，-D 只收引导键）。
    # 首个裸 -- 之后的 token 原样保留 —— 见 cli/_reserved.py。
    reserved = extract_reserved(list(argv))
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

    # 入口负责把组件注册进 _REGISTRY（Session 本体不导入任何组件）。
    from . import _components  # noqa: F401

    # Session 拥有进程环境：配置在构造期加载，失败时 parser 仍要能报错。
    params = ComponentParams()
    params.config = ConfigParams(overrides=reserved.overrides,
                                 enable_logging=True)
    if reserved.plugin_settings:
        params.plugin_view = PluginViewParams(
            overrides=reserved.plugin_settings)

    config_error: Optional[BaseException] = None
    session: Optional[Session] = None
    try:
        session = Session(build_boot(reserved), params)
    except (ValueError, OSError) as e:
        config_error = e

    parser = build_parser(session.config if session is not None else None)
    if config_error is not None:
        _set_pending_errors(parser, [f"配置错误：{config_error}"])
    args = parser.parse_args(argv)
    # 首个裸 -- 之后的逐字尾段（None = 没写分隔符）：只有 scripts run 消费。
    args.reserved_tail = reserved.tail

    # help 不需要命令环境；配置错误时只告警，帮助仍然可用。
    if str(getattr(args, "cmd", "") or "") == "help":
        from ._help import print_help_topic
        print_help_topic(parser, getattr(args, "topic", None))
        if session is not None:
            session.close()
        return

    if session is None:
        fail(Exit.CONFIG, f"配置错误：{config_error}")

    session.set_args(args)
    _log.debug("config: root=%s data=%s content=%s log_level=%r log_file=%r",
               session.paths.project_root, session.paths.data_dir,
               session.config.snapshot.content,
               session.config.snapshot.log.level,
               session.config.snapshot.log.file)

    try:
        with session_scope(session, global_fallback=True):
            # 身份在这里授予：命令只收到一枚 token，不自己派生、不自己挑
            grant = _grant_for(args)
            token = None
            if grant is not None:
                cli_token, app_token = startup_tokens(session)
                token = cli_token if grant == "cli" else app_token
            args.func(session, token)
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
