# -*- coding: utf-8 -*-
"""配置组件：Session 构造期完成装载、类型模式、日志与诊断。"""
from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from ..core.console import setup_logging, shutdown_logging
from ..core.session import marks
from .adapters import to_bool
from .app import AppConfig, load_app_config
from .loader import report_problems

if TYPE_CHECKING:
    from ..core.session import Session


class ConfigParams(TypedDict, total=False):
    """``ConfigComponent`` 的构造参数。"""

    overrides: dict[str, str]
    enable_logging: bool


@marks.field("config", "AppConfig")
@marks.bootstrap
@marks.params(ConfigParams)
@marks.stub_import(["from src.config.app import AppConfig"])
class ConfigComponent:
    """``session.config``：全应用配置的唯一加载点。

    ``type.mode`` / ``type.strict`` 只认引导期（``Boot``）；配置字段里不再
    定义它们。顺序固定为「装载 → 应用类型模式 → 装配日志 → 上报诊断」：
    诊断走正常 logger，早于 ``setup_logging`` 只能落到 lastResort。
    """

    def __init__(self, session: "Session", params: ConfigParams,
                 *, token: object = None) -> None:
        value = load_app_config(session.boot,
                                overrides=params.get("overrides", {}))

        from ..typecheck import apply_config

        strict = (to_bool(session.boot.type_strict)
                  if session.boot.type_strict is not None else None)
        apply_config(session.boot.type_mode, strict)

        if params.get("enable_logging", True):
            setup_logging(value.snapshot.log.level, value.snapshot.log.file,
                          value.snapshot.log.stream)
            session.register("logging", shutdown_logging)
        report_problems(value.problems)
        self.value: AppConfig = value


__all__ = ["ConfigComponent", "ConfigParams"]
