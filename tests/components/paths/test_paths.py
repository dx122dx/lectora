# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Paths：目录布局的唯一拼写处，以及 TaskManager 的根目录固化。"""
from __future__ import annotations

from pathlib import Path

from tests.support import (make_boot, make_config, make_session_from,
                           make_task_policy)
from lectora.components.config import AppConfig
from lectora.core.session import Session, install_session
from lectora.components.paths import (PLUGIN_TRUST_FILENAME, SOURCES_LOCK_FILENAME,
                       TOKENS_FILENAME, Paths, lock_dir)
from lectora.components.task import TaskManager
from lectora.components.paths.component import PathsComponent


def test_layout_from_config(tmp_path: Path):
    paths = Paths.from_boot(make_boot(tmp_path),
                            make_config(root=tmp_path).snapshot)

    assert paths.project_root == tmp_path
    assert paths.data_dir == tmp_path / "data"
    assert paths.content_dir == tmp_path / "content"
    assert paths.assets_dir == tmp_path / "assets"
    assert paths.tasks_dir == tmp_path / "tasks"
    assert paths.overrides_dir == tmp_path / "data" / "overrides"
    assert paths.plugin_code_dir == tmp_path / "plugins"


def test_lock_layout(tmp_path: Path):
    paths = Paths.from_boot(make_boot(tmp_path),
                            make_config(root=tmp_path).snapshot)
    lock = tmp_path / "data" / "lock"

    assert paths.lock_dir == lock
    assert paths.token_store == lock / TOKENS_FILENAME
    assert paths.plugin_trust == lock / PLUGIN_TRUST_FILENAME
    assert paths.sources_lock == lock / SOURCES_LOCK_FILENAME
    assert lock_dir(tmp_path / "data") == lock


def test_overrides_flow_into_paths(tmp_path: Path):
    """``-c`` 覆盖过的目录必须出现在 Paths 里（否则两边各算一份）。"""
    assets = tmp_path / "a"
    content = tmp_path / "c"
    tasks = tmp_path / "t"
    overrides = tmp_path / "o"
    cfg = make_config(root=tmp_path, overrides={
        "assets": str(assets), "content": str(content),
        "tasks.dir": str(tasks), "overrides": str(overrides)})

    paths = Paths.from_boot(make_boot(tmp_path), cfg.snapshot)
    assert paths.assets_dir == assets
    assert paths.content_dir == content
    assert paths.tasks_dir == tasks
    assert paths.overrides_dir == overrides


def test_task_manager_root_comes_from_assembler(tmp_path: Path,
                                                session: Session):
    """根目录由装配方给定：会话把 ``paths.tasks_dir`` 交给它。"""
    mgr = TaskManager(session.get[PathsComponent]().tasks_dir, make_task_policy())
    assert mgr.root == session.get[PathsComponent]().tasks_dir


def test_task_manager_root_does_not_follow_session_swap(tmp_path: Path,
                                                        session: Session):
    """构造期固化：换一个 Session 不影响已建 manager 的根目录。"""
    mgr = TaskManager(session.get[PathsComponent]().tasks_dir, make_task_policy())
    root = mgr.root

    other = tmp_path / "other-tasks"
    cfg = make_config(root=tmp_path, overrides={"tasks.dir": str(other)})
    swapped = make_session_from(cfg)
    try:
        install_session(swapped)
        assert TaskManager(other, make_task_policy()).root == other
        assert mgr.root == root
    finally:
        swapped.close()
        install_session(session)
