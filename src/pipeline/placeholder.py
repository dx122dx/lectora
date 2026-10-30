# -*- coding: utf-8 -*-
"""占位符章节的执行入口：VFS 首次读取占位章节时回调。

VFS 的 ``read`` 是同步契约：任务提交后必须等到结束再返回章节，因此这里
阻塞等待任务快照。任务挂在当前 Session 的任务管理器上，日志与产物随任务
回收。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.console import get_logger
from ..core.session import current
from .steps import load_pipeline_file, run_subpipeline

if TYPE_CHECKING:
    from ..content.model import Chapter
    from ..security import TokenLike
    from ..tasks import Task

_log = get_logger("placeholder")


def run_placeholder(chapter: "Chapter", work_dir: str, *,
                    token: "TokenLike") -> None:
    """执行占位章节对应的 pipeline；失败即抛，由 VFS.read 向上传播。"""
    sess = current()
    ctx = sess.ctx
    task = sess.tasks.create(
        "placeholder", work_dir, title=f"加载 {work_dir}",
        token=token, render=True)

    def _run(t: "Task") -> None:
        pf = load_pipeline_file(chapter, sess.data_dir)
        _log.debug("占位符加载 rel=%s pipeline=%s token=%s",
                   work_dir, pf.steps, bool(pf.token))
        run_subpipeline(
            pf.steps, work_dir, ctx.vfs,
            sink=t.sink,
            lock_dir=sess.lock_dir,
            registry=ctx.plugin_registry,
            token=pf.token,
            cancel=t.check_cancel,
            temp_dir=t.temp_dir(),
        )

    sess.tasks.submit(task, _run)
    snap = task.wait()
    if snap.get("state") != "done":
        err = snap.get("error") or snap.get("state")
        _log.error("占位符加载失败 rel=%s: %s", work_dir, err)
        raise RuntimeError(err)
    _log.debug("占位符加载完成 rel=%s", work_dir)


__all__ = ["run_placeholder"]
