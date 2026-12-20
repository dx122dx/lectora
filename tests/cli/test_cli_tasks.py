# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""tasks CLI：list/info 只读，prune 显式清理。"""
from __future__ import annotations

import argparse
import time

from tests.support import find_node, make_config, make_session_from
from lectora.components.config import AppConfig
from lectora.core.session import Session, session_scope
from lectora.components.task import TaskManager, TaskState, task_policy_from_config
from lectora.components.cli.component import CliComponent


def _config(tmp_path) -> AppConfig:
    return make_config(root=tmp_path,
                     overrides={"tasks.task-ttl": "1"})


def _seed(tmp_path):
    config = _config(tmp_path)
    policy = task_policy_from_config(config)
    mgr = TaskManager(root=tmp_path / "tasks", policy=policy)
    task = mgr.create("demo", "k", title="测试任务")
    task.temp_dir("work").mkdir(parents=True, exist_ok=True)
    with mgr._lock:
        task.state = TaskState.DONE
        task.finished_at = time.monotonic() - 100
        task.finished_wall = time.time() - 100
        mgr._finished_at[(task.kind, task.key)] = task.finished_at
    mgr._write_index()
    return config, task.id


def _run(config, action, **kw):
    sess = make_session_from(config)
    args = argparse.Namespace(**kw)
    with session_scope(sess, global_fallback=True):
        find_node(sess.get[CliComponent](), "tasks", action).run(args)


def test_list_is_readonly_and_marks_expired(tmp_path, capsys):
    config, task_id = _seed(tmp_path)
    _run(config, "list", kind="", state="")
    out = capsys.readouterr().out
    assert "demo" in out and "k" in out and "是" in out

    # list 不清理：再开一个 manager 仍能看到
    policy = task_policy_from_config(config)
    assert TaskManager(root=tmp_path / "tasks", policy=policy).list()

    _run(config, "info", target=task_id, logs=5)
    assert "测试任务" in capsys.readouterr().out

    _run(config, "prune")
    capsys.readouterr()
    assert TaskManager(root=tmp_path / "tasks", policy=policy).list() == []
