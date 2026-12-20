# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""task 域 Session 组件声明。"""
from __future__ import annotations

from typing import TYPE_CHECKING

from lectora.components.config.component import ConfigComponent
from lectora.components.paths.component import PathsComponent
from lectora.core.session import Component, marks
from lectora.typecheck import FreeDict

from .manager import TaskManager
from .policy import task_policy_from_config

if TYPE_CHECKING:
    from lectora.core.session import Session


@marks.component("tasks")
@marks.dependencies(ConfigComponent, PathsComponent)
class TaskComponent(Component[TaskManager]):
    """Session 的任务表（``session.get[TaskComponent]()``）。

    生命周期策略来自配置（缺失时回落到默认）；``cleanup`` 停机会等在跑
    任务结束再停 sweeper —— 收尾栈按创建顺序逆序调用它。
    """

    def __init__(self, session: "Session", params: FreeDict,
                 *, token: object = None) -> None:
        policy = task_policy_from_config(session.get[ConfigComponent]())
        self.session: "Session" = session
        self.value: TaskManager = TaskManager(
            session.get[PathsComponent]().tasks_dir, policy)

    def cleanup(self) -> None:
        self.value.close()


__all__ = ["TaskComponent"]
