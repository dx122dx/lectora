# -*- coding: utf-8 -*-
"""任务生命周期策略：TTL / 容量 / 心跳 / 日志上限 / 体积 / 宽限 / 清理周期。

默认值只存在于 ``lectora.components.config.FIELDS``：本模块不写死任何生命周期数值，
缺失配置时经 :func:`default_task_policy` 惰性读取。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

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


def default_task_policy() -> TaskPolicy:
    """从配置字段默认值组装策略（唯一来源：``lectora.components.config.FIELDS``）。"""
    from lectora.components.config import FIELD_BY_PATH

    def default(key: str) -> Any:
        return FIELD_BY_PATH[("tasks", key)].default

    return TaskPolicy(
        task_ttl=float(default("task-ttl")),
        max_tasks=int(default("max-tasks")),
        stale_after=float(default("stale-after")),
        log_limit=int(default("log-limit")),
        product_ttl=float(default("product-ttl")),
        web_product_ttl=float(default("web-product-ttl")),
        product_max_size=int(default("product-max-size")),
        orphan_grace=float(default("orphan-grace")),
        sweep_interval=float(default("sweep-interval")),
    )


def task_policy_from_config(
        config: Optional["AppConfig"]) -> Optional[TaskPolicy]:
    if config is None:
        return None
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
