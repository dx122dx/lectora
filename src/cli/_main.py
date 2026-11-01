# -*- coding: utf-8 -*-
"""CLI 主入口：剥离保留参数 → AppConfig → Session → 授予身份 → 派发 → 收尾。"""
from __future__ import annotations

import sys
from typing import Any, Callable, Literal, Optional, Tuple

from ..core.config import AppConfig, ConfigError
from ..core.console import err_console, get_logger
from ..core.session import Session, session_scope
from ..plugin.settings import set_cli_overrides
from ..resource.permissions import (APP_PERMISSIONS, CLI_PERMISSIONS,
                                    PLACEHOLDER_PERMISSIONS)
from ..resource.types import ResourceError
from ..security import Token, TokenKind
from ._errors import exit_for_code, fail
from ._exit import Exit
from ._parser import LEGACY_SOURCES_CMD, PROJECT_ROOT, build_parser
from ._reserved import extract_reserved

_log = get_logger("cli")

#: 入口授予的身份种类；``None`` = 这条命令不需要任何身份。
Grant = Optional[Literal["cli", "app"]]

#: 命令 → 授予身份。身份由**入口**决定：命令自己既不选择也不派生，
#: 只收到一枚 ``token``（缺项由 test_cli_smoke 的覆盖性用例守住）。
_GRANTS: dict[str, Callable[[Any], Grant]] = {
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


def startup_tokens(session: Session) -> Tuple[Token, Token, Token]:
    """``ROOT → cli → app``，另加占位符专用身份。

    ROOT 是启动级凭证：派生完就不再被任何结构持有（``SecurityManager`` 只留
    digest），因此运行期没有任何途径再造一枚。
    """
    sec = session.security
    root = sec.take_root()
    cli_token = sec.derive(root, CLI_PERMISSIONS, kind=TokenKind.RUNTIME,
                           prefix="cli", note="internal:cli")
    app_token = sec.derive(cli_token, APP_PERMISSIONS, kind=TokenKind.RUNTIME,
                           prefix="app", note="internal:app")
    placeholder_token = sec.derive(
        root, PLACEHOLDER_PERMISSIONS, kind=TokenKind.RUNTIME,
        prefix="placeholder", note="internal:placeholder")
    return cli_token, app_token, placeholder_token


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
            # 身份在这里授予：命令只收到一枚 token，不自己派生、不自己挑
            grant = _grant_for(args)
            token = None
            if grant is not None:
                cli_token, app_token, placeholder_token = startup_tokens(session)
                session.set_library_token(placeholder_token)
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
