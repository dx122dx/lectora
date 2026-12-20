# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""任务创建类型注册表：类型列表、未知类型与懒加载内置类型。"""
from __future__ import annotations

import pytest

from lectora.components.task.types import (TaskCreated, TaskType,
                                           TaskTypeError, TaskTypeSchema,
                                           get_task_type, list_task_types,
                                           register_task_type)
from lectora.typecheck import FreeDict


class _Dummy(TaskType):
    id = "dummy-test"
    label = "测试类型"
    description = "测试用"

    def schema(self, params: FreeDict, *, token=None) -> TaskTypeSchema:
        return {"id": self.id, "label": self.label,
                "description": self.description, "fields": []}

    def create(self, params: FreeDict, *, token=None,
               copy_to: str = "") -> TaskCreated:
        return {"type": self.id, "tasks": []}


def test_builtin_types_registered():
    types = {t["id"]: t for t in list_task_types()}
    assert "export" in types and "update" in types
    assert types["export"]["label"]


def test_register_and_get_custom_type():
    register_task_type(_Dummy())
    got = get_task_type("dummy-test")
    assert got.id == "dummy-test"
    assert any(t["id"] == "dummy-test" for t in list_task_types())


def test_unknown_type_raises_not_found():
    with pytest.raises(TaskTypeError) as e:
        get_task_type("no-such-type")
    assert e.value.code == "not_found"


def test_register_requires_id():
    class _Bad(_Dummy):
        id = ""

    with pytest.raises(ValueError):
        register_task_type(_Bad())
