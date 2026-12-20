# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""任务生命周期策略：TTL / 容量 / 心跳 / 日志上限 / 体积 / 宽限 / 清理周期。

默认值只存在于 ``lectora.components.config.FIELDS``：本模块不写死任何生命周期
数值，由 :func:`task_policy_from_config` 从配置快照读取。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lectora.components.config import AppConfig


@dataclass(frozen=True)
class TaskPolicy:
    """任务生命周期策略（字段全部必填：默认值只来自 ``FIELDS``）。"""

    task_ttl: float
    max_tasks: int
    stale_after: float
    log_limit: int
    product_ttl: float
    web_product_ttl: float
    product_max_size: int
    orphan_grace: float
    sweep_interval: float


def task_policy_from_config(config: "AppConfig") -> TaskPolicy:
    tasks = config.snapshot.tasks
    return TaskPolicy(
        task_ttl=float(tasks.task_ttl),
        max_tasks=int(tasks.max_tasks),
        stale_after=float(tasks.stale_after),
        log_limit=int(tasks.log_limit),
        product_ttl=float(tasks.product_ttl),
        web_product_ttl=float(tasks.web_product_ttl),
        product_max_size=int(tasks.product_max_size),
        orphan_grace=float(tasks.orphan_grace),
        sweep_interval=float(tasks.sweep_interval),
    )
