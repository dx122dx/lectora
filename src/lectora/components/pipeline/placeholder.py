# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""占位符章节的执行入口：VFS 首次读取占位章节时回调。

VFS 的 ``read`` 是同步契约：任务提交后必须等到结束再返回章节，因此这里
阻塞等待任务快照。依赖（VFS / 任务管理器 / 目录 / 注册表 / 凭证）由装配方在
``partial`` 里一次绑定 —— 回调可能在任意线程里跑，不回查进程环境。
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Optional

from lectora.utils.console import get_logger
from .steps import load_pipeline_file, run_subpipeline

if TYPE_CHECKING:
    from lectora.components.content.model import Chapter
    from lectora.components.content.vfs import VFS
    from lectora.components.module.registry import ModuleRegistry
    from lectora.components.resource.uri import UriRegistry
    from lectora.components.security import TokenLike
    from lectora.components.task import Task, TaskManager

_log = get_logger("placeholder")


def run_placeholder(chapter: "Chapter", work_dir: str, *,
                    vfs: "VFS",
                    tasks: "TaskManager",
                    registry: "UriRegistry",
                    data_dir: Path,
                    lock_dir: Path,
                    modules: Optional["ModuleRegistry"],
                    token: Optional["TokenLike"]) -> None:
    """执行占位章节对应的 pipeline；失败即抛，由 VFS.read 向上传播。"""
    task = tasks.create(
        "placeholder", work_dir, title=f"加载 {work_dir}",
        token=token, render=True)

    def _run(t: "Task") -> None:
        pf = load_pipeline_file(chapter, data_dir)
        _log.debug("占位符加载 rel=%s pipeline=%s token=%s",
                   work_dir, pf.steps, bool(pf.token))
        run_subpipeline(
            pf.steps, work_dir, vfs,
            registry=registry,
            sink=t.sink,
            lock_dir=lock_dir,
            modules=modules,
            token=pf.token,
            cancel=t.check_cancel,
            temp_dir=t.temp_dir(),
        )

    tasks.submit(task, _run)
    snap = task.wait()
    if snap.get("state") != "done":
        err = snap.get("error") or snap.get("state")
        _log.error("占位符加载失败 rel=%s: %s", work_dir, err)
        raise RuntimeError(err)
    _log.debug("占位符加载完成 rel=%s", work_dir)


__all__ = ["run_placeholder"]
