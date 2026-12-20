# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""配置组件：Session 构造期完成装载、类型模式、日志与诊断。"""
from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from lectora.utils.console import setup_logging, shutdown_logging
from lectora.core.session import marks
from lectora.utils.config import render_problems
from lectora.utils.errors import ConfigError
from .app import AppConfig, load_app_config
from .loader import report_problems

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("config", bootstrap=True)
class ConfigComponent(marks.Component[AppConfig]):
    """``session.get[ConfigComponent]()``：全应用配置的唯一加载点。

    顺序固定为「装载 → 严格模式判定 → 应用类型校验配置 → 装配日志 → 上报
    诊断」：诊断走正常 logger，早于 ``setup_logging`` 只能落到 lastResort。
    """

    class Params(TypedDict, total=False):
        """``ConfigComponent`` 的构造参数。"""

        overrides: dict[str, str]
        enable_logging: bool

    def __init__(self, session: "Session",
                 params: ConfigComponent.Params,
                 *, token: object = None) -> None:
        boot = session.boot.snapshot
        value = load_app_config(session.boot,
                                overrides=params.get("overrides", {}))

        # 严格模式一次看全：只说问题本身（不回落、不忽略），且早于日志装配
        if boot.config_fail_fast and value.problems:
            raise ConfigError(render_problems(value.problems, strict=True))

        from lectora.typecheck import apply_config

        t = value.snapshot.type
        apply_config(check_rate=t.check.max_rate, strict=t.strict,
                     bucket_capacity=t.check.bucket_capacity,
                     bucket_ttl=t.check.bucket_ttl,
                     report_interval=t.check.report_interval)

        if params.get("enable_logging", True):
            setup_logging(value.snapshot.log.level, value.snapshot.log.file,
                          value.snapshot.log.stream)
            session.add_cleanup("logging", shutdown_logging)
        report_problems(value.problems)
        self.value: AppConfig = value


__all__ = ["ConfigComponent"]
