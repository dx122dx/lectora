# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``tasks/index.json`` 的读写与元数据投影。

索引只记录仍持有目录的任务，让进程重启后产物仍有归属；它不含 token、
日志与错误堆栈。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Optional, TypedDict

from lectora.typecheck import FreeDict, check_out

from lectora.utils.console import get_logger
from .model import Task

_log = get_logger("tasks")

_INDEX_FILE = "index.json"


class TaskMeta(TypedDict, total=False):
    """``tasks/index.json`` 的单条元数据（不存 token / 日志 / 错误堆栈）。"""
    id: str
    kind: str
    key: str
    title: str
    state: str
    web: bool
    persistent: bool
    started_wall: float
    finished_wall: float
    last_access_wall: float
    files: dict[str, str]          # name -> 相对 product 目录的路径
    size: int                      # product 目录字节数


class TaskIndexDoc(TypedDict):
    """``tasks/index.json`` 的顶层文档：格式版本 + 任务元数据数组。"""
    version: int
    tasks: list[TaskMeta]


def wall_to_mono(wall: float, now_wall: float, now_mono: float) -> float:
    """wall 时间 → 当前进程的 monotonic（仅用于排序 / elapsed 展示）。"""
    if wall <= 0:
        return 0.0
    return max(0.0, now_mono - (now_wall - wall))


def read_records(path: Path) -> list[FreeDict]:
    """读索引里的 ``tasks`` 数组；文件缺失 / 损坏 / 结构异常都按空表处理。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        _log.warning("任务索引无法读取，按空表启动：%s", e)
        return []

    items = raw.get("tasks") if isinstance(raw, dict) else None
    return items if isinstance(items, list) else []


def write_records(path: Path, metas: list[TaskMeta]) -> None:
    """原子写索引（``mkstemp`` + ``os.replace``）；失败只记日志。"""
    metas.sort(key=lambda m: (m.get("finished_wall") or 0.0,
                              m.get("kind") or "",
                              m.get("key") or ""))
    tmp_path: Optional[str] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        doc = check_out({"version": 1, "tasks": metas}, TaskIndexDoc,
                        where="tasks/index")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp_path, path)
        tmp_path = None
    except Exception as e:  # noqa: BLE001 —— 索引失败不影响任务
        _log.warning("任务索引写入失败：%s", e)
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def meta_from_task(task: Task, product_base: Path) -> TaskMeta:
    """把任务投影成索引记录；产物路径统一成相对 product 目录的 POSIX 串。"""
    files: dict[str, str] = {}
    try:
        base_resolved = product_base.resolve()
    except OSError:
        base_resolved = product_base
    for name, path in task.files.items():
        try:
            rel = Path(path).resolve().relative_to(base_resolved)
        except (OSError, ValueError):
            continue
        files[str(name)] = rel.as_posix()
    return TaskMeta(
        id=task.id, kind=task.kind, key=task.key, title=task.title,
        state=task.state.value, web=task.web,
        persistent=task.persistent,
        started_wall=task.started_wall,
        finished_wall=task.finished_wall,
        last_access_wall=task.last_access_wall,
        files=files, size=max(0, int(task.product_size)))


def should_persist(task: Task) -> bool:
    """只有占过磁盘或留下产物的任务才需要重启后恢复。"""
    return (task._has_disk or bool(task.files)
            or task.product_size > 0)
