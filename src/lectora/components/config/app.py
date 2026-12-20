# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""AppConfig：配置值快照（+ 诊断）与装载入口。

``root`` / ``data/`` / 配置文件位置属于引导期，由
:class:`~lectora.core.bootstrap.Boot` 持有；本模块不复制这些值。
装载本身（来源合并 / 键校验 / 适配 / 诊断）由 :mod:`lectora.components.config.schema` 完成。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

from lectora.utils.config import Problem
from .loader import load_config
from .schema import schema

if TYPE_CHECKING:
    from lectora.core.bootstrap import Boot
    from .schema import ConfigSnapshot


class AppConfig:
    """全应用配置值：快照 + 诊断。

    配置值统一以 ``app_config.snapshot.<路径段>`` 访问（``-`` → ``_``）；
    诊断由 Session 在日志就绪后上报，要不要因此终止由调用方决定。
    """

    snapshot: "ConfigSnapshot"
    problems: list[Problem]

    def __init__(self, snapshot: "ConfigSnapshot",
                 problems: Sequence[Problem] = ()) -> None:
        self.snapshot = snapshot
        self.problems = list(problems)


def load_app_config(boot: "Boot", *,
                    overrides: dict[str, str] | None = None) -> AppConfig:
    """按引导期事实装载配置；``overrides`` 只含 ``-c`` 的配置键。"""
    raw = load_config(config_file=boot.snapshot.config_file,
                      data_dir=boot.snapshot.data)
    problems, snapshot = schema.load(raw, dict(overrides or {}),
                                     root=boot.snapshot.root)
    return AppConfig(snapshot, problems)


__all__ = ["AppConfig", "load_app_config"]
