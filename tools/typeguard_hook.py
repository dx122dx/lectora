#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""agent 入口：给 ``lectora`` 全包装 typeguard import hook（开发期诊断）。

用法::

    python agent.py --agent:tools/typeguard_hook.py browse

为什么必须走 agent：``main.py`` 第一行就 ``from lectora.cli import main``，而
hook 只对「安装之后导入」的模块生效；那时再装已经漏掉整条启动链。``agent.py``
的 ``premain`` 在任何 ``lectora.*`` 导入之前执行，是唯一可行的挂载点。

本模块**不得 import ``lectora.*``**：提前导入的模块不会被 hook 覆盖。
"""
from __future__ import annotations

import logging
import sys
from typing import Any

log = logging.getLogger("reader.typeguard")

#: 动态执行 / 参数改写层：注解未收敛，装饰后只会产生与业务无关的噪音。
IGNORE: tuple[str, ...] = (
    "lectora.typecheck",
    "lectora.cli",
    "lectora.components.module.builtins",
    "lectora.components.plugin",
)

_seen = 0


def _on_failure(exc: BaseException, memo: Any) -> None:
    """``typecheck_fail_callback``：记录并继续，不中断业务。"""
    global _seen
    _seen += 1
    where = "?"
    try:
        g = getattr(memo, "globals", None) or {}
        mod = g.get("__name__", "") if isinstance(g, dict) else ""
        fn = getattr(memo, "func_name", None)
        where = f"{mod}.{fn}" if fn else str(mod or "?")
    except Exception:
        pass
    log.warning("[internal] %s: %s", where, exc)


def premain(args: str) -> None:
    """agent 钩子：装 hook。``args`` 保留给 ``--agent:...=...``，当前不用。"""
    del args
    try:
        import typeguard
        from typeguard import CollectionCheckStrategy, install_import_hook
    except ImportError:
        print("[typeguard] 未安装，跳过内部运行时检查"
              "（需要 dev 依赖 typeguard）", file=sys.stderr)
        return

    typeguard.config.collection_check_strategy = CollectionCheckStrategy.ALL_ITEMS
    typeguard.config.typecheck_fail_callback = _on_failure
    install_import_hook(("lectora",), ignore_packages=IGNORE)


__all__ = ["IGNORE", "premain"]
