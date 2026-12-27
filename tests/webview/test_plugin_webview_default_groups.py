# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""默认网页权限组：旧 load / export 合并进任务权限组。"""
from __future__ import annotations

from tests.webview._webview_support import DEFAULT_AUTH_GROUPS  # pyright: ignore[reportAttributeAccessIssue]
from lectora.components.pipeline.source import source_permissions
from lectora.components.security import (DEFAULT_PERMISSIONS, SecurityManager,
                                         TokenKind)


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


def test_update_group_covers_source_runtime_permissions():
    """更新任务子 token 由浏览器 token 派生，父组必须覆盖源运行期写入区。"""
    update = DEFAULT_AUTH_GROUPS["task-new-update"]
    sec = SecurityManager()
    root = sec.take_root()
    parent = sec.derive(root, list(update["permission"]),
                        kind=TokenKind.PERSISTENT, name="browser",
                        note="test:update-group")
    for ns, name in (("lgqm.halu.lu", "lzjluzijie"),
                     ("lgqm.huijiwiki.com", "huijiwiki"),
                     ("sudugu", "sudugu-51")):
        wanted = source_permissions(ns, name)
        assert sec.granted_subset(parent, wanted) == wanted
        child = sec.derive(parent, list(wanted),
                           kind=TokenKind.EPHEMERAL, name=None, ttl=60)
        for uri in (
            f"json://assets/sources/{ns}:{name}/constants.json",
            f"open://assets/sources/{ns}:{name}/cache/x.bin",
            f"json://assets/plugins/{ns}/urls.json",
            f"open://assets/plugins/{ns}/urls.json",
            f"json://assets/modules/{ns}:get-txt/meta.json",
            f"open://assets/modules/{ns}:get-txt/meta.json",
            "open://assets/cache/abc.png",
            "get://assets/local/anything",
            "get://content/Halu/0001/0001",
        ):
            assert sec.check(child, uri) is None, uri
