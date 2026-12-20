# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""默认网页权限组：旧 load / export 合并进任务权限组。"""
from __future__ import annotations

from lectora.components.config import DEFAULT_AUTH_GROUPS
from lectora.components.security import DEFAULT_PERMISSIONS


def test_old_groups_merged_into_task_groups():
    assert "load" not in DEFAULT_AUTH_GROUPS
    assert "export" not in DEFAULT_AUTH_GROUPS
    view = DEFAULT_AUTH_GROUPS["task-view"]
    assert view["type"] == "default"
    # 覆盖旧的占位符加载状态与导出快照查看
    assert "get://task/item/**" in view["permission"]
    assert "get://task/list**" in view["permission"]
    manage = DEFAULT_AUTH_GROUPS["task-manage"]
    assert manage["type"] == "default"
    assert "get://task/cancel/**" in manage["permission"]
    assert "get://task/delete/**" in manage["permission"]
    export = DEFAULT_AUTH_GROUPS["task-new-export"]
    assert export["type"] == "default"
    assert "get://task/create/export**" in export["permission"]
    update = DEFAULT_AUTH_GROUPS["task-new-update"]
    assert update["type"] == "optional"
    assert "get://task/create/update**" in update["permission"]


def test_default_permissions_do_not_grant_update_creation():
    assert any(p == "get://task/create/export**"
               for p in DEFAULT_PERMISSIONS)
    assert not any("task/create/update" in p for p in DEFAULT_PERMISSIONS)
