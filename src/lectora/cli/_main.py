# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""CLI 入口：剥离保留参数 → Boot → Session → 交给 ``CliComponent`` 执行。

执行面（解析、命令、帮助、退出码）全在 :mod:`lectora.components.cli`；
本模块只负责进程级引导与异常到退出码的兜底。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from lectora.components.cli.component import CliComponent
from lectora.components.config import ConfigError, render_problems
from lectora.components.config.component import ConfigComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.plugin.component import PluginViewComponent
from lectora.components.resource.types import ResourceError
from lectora.core.bootstrap import Boot, load_boot
from lectora.core.session import Session, session_scope
from lectora.utils.console import err_console, get_logger

from ._reserved import ReservedArgs, extract_reserved

_log = get_logger("cli")

#: 仓库根（``src/lectora/cli/_main.py`` 往上三层）。
PROJECT_ROOT = Path(__file__).resolve().parents[3]

#: 顶层旧命令名：只提示改名、不执行（在 argparse 之前按首个位置参数拦下）。
LEGACY_SOURCES_CMD = "update"


def build_boot(reserved: ReservedArgs) -> Boot:
    """``-D`` 键 → :class:`Boot`；非法值按配置错误终止（一次看全）。"""
    boot = load_boot(reserved.defines, default_root=PROJECT_ROOT)
    if boot.problems:
        raise ConfigError(render_problems(boot.problems, strict=True,
                                          title="启动参数错误。", prefix="-D"))
    return boot


def _fallback_for_config_error(argv: list[str],
                               tail: Optional[list[str]],
                               error: Optional[BaseException]) -> None:
    """配置损坏、Session 建不起来时的出口：帮助仍可用，其余按配置错误终止。

    解析器与帮助渲染是组件包的模块级函数、不依赖 Session，因此这里用无配置
    默认值重建一份 —— 配置坏了也要能看 ``-h`` / ``help``。
    """
    from lectora.components.cli.errors import fail
    from lectora.components.cli.exit import Exit
    from lectora.components.cli.help import print_help_topic
    from lectora.components.cli.parser import build_parser, set_pending_errors

    parser = build_parser(None)
    set_pending_errors(parser, [f"配置错误：{error}"])
    args = parser.parse_args(argv)
    args.reserved_tail = tail
    if str(getattr(args, "cmd", "") or "") == "help":
        print_help_topic(parser, getattr(args, "topic", None))
        return
    fail(Exit.CONFIG, f"配置错误：{error}")


def main(argv: Optional[list[str]] = None) -> None:
    if argv is None:
        argv = sys.argv[1:]

    from lectora.components.cli.errors import exit_for_code, fail
    from lectora.components.cli.exit import Exit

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

    config_error: Optional[BaseException] = None
    session: Optional[Session] = None
    try:
        session = Session(build_boot(reserved))
        session.register[ConfigComponent](
            ConfigComponent.Params(overrides=reserved.overrides,
                                   enable_logging=True))
        if reserved.plugin_settings:
            session.register[PluginViewComponent](
                PluginViewComponent.Params(
                    overrides=reserved.plugin_settings))
        # 依赖由组件声明的 @marks.dependencies 自动拉起。
        session.register[CliComponent]()
    except (ValueError, OSError) as e:
        if session is not None:
            session.close()
        session = None
        config_error = e

    if session is None:
        _fallback_for_config_error(argv, reserved.tail, config_error)
        return

    paths = session.get[PathsComponent]()
    config = session.get[ConfigComponent]()
    _log.debug("config: root=%s data=%s content=%s log_level=%r log_file=%r",
               paths.project_root, paths.data_dir,
               config.snapshot.content,
               config.snapshot.log.level,
               config.snapshot.log.file)

    try:
        with session_scope(session, global_fallback=True):
            session.get[CliComponent]().run(argv)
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
