# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一任务门面：状态 / 进度 / 工作目录 / 身份 / 取消 / 淘汰。

这里是**任务状态的唯一真源**。渲染仍归 :mod:`lectora.utils.console`（``RichHub``），
本包只负责：

- 生命周期：``create → submit → finish/fail/cancel``；
- 进度：``Task.sink`` 写状态并转发渲染；``Task.stage`` 复用 ``Stage`` 的
  多级进度与节流；
- 工作目录：``tasks/temp/<kind>/<id>``（随任务删除）与
  ``tasks/product/<kind>/<id>``（产物，按 TTL / 体积上限保留）；
- 元数据：``tasks/index.json`` 记录仍持有目录的任务，进程重启后产物仍有归属；
- 身份：``Task.derive_token`` 派生最小权限子 token，收尾统一回收；
- 淘汰：结束态 TTL + 容量；运行中心跳判僵尸；``persistent`` 任务豁免。

所有可调策略来自 :class:`TaskPolicy`（TTL / 容量 / 心跳 / 日志上限 / 体积 /
宽限 / 清理周期）。默认值只存在于 ``lectora.components.config.FIELDS``：本包不写死
任何生命周期数值，一律经 :func:`task_policy_from_config` 从配置快照读取。

**分层约束**：本包只能依赖标准库与 ``lectora.utils.console``。
``SecurityManager`` / ``lectora.components.config`` 一律在方法内惰性导入，
避免与 ``pipeline`` / ``content`` / ``module`` 形成循环。
"""
from .index import TaskMeta
from .manager import TaskManager
from .model import (Task, TaskCancelled, TaskSnapshot, TaskStage,
                    TaskState)
from .policy import TaskPolicy, task_policy_from_config
from .types import (TaskCreated, TaskFieldOption, TaskFieldView, TaskRef,
                    TaskType, TaskTypeError, TaskTypeSchema, TaskTypeView,
                    get_task_type, list_task_types, register_task_type,
                    task_ref)

__all__ = [
    "Task", "TaskManager", "TaskPolicy", "TaskMeta", "TaskSnapshot",
    "TaskStage",
    "TaskState", "TaskCancelled", "task_policy_from_config",
    "TaskType", "TaskTypeError", "TaskFieldOption", "TaskFieldView",
    "TaskTypeView", "TaskTypeSchema", "TaskRef", "TaskCreated",
    "register_task_type", "list_task_types", "get_task_type", "task_ref",
]
