# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""任务本体：状态、快照 schema 与 ``Task`` 句柄。

生命周期由 :class:`lectora.components.task.manager.TaskManager` 持有并加锁；本模块不反向
依赖 manager（仅类型注解），也不做索引持久化。
"""
from __future__ import annotations

import shutil
import threading
import time
from collections import deque
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, TypedDict

from lectora.utils.console import Progress, ProgressSink, Stage, get_logger

if TYPE_CHECKING:
    from .manager import TaskManager

_log = get_logger("tasks")


class TaskCancelled(RuntimeError):
    """任务被取消（协作式：只在 ``check_cancel`` 检查点抛出）。"""


class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


class TaskStage(TypedDict):
    """活动子阶段进度（主阶段仍写 ``done/total/current/phase`` 顶层字段）。"""
    depth: int
    phase: str
    title: str
    mode: str
    done: int
    total: int
    current: str
    eta: Optional[float]


_ETA_WINDOW = 20.0


class _LaneSpeed:
    """单条轨道的滚动速度窗口；阶段 / 模式 / 总量变化时重置样本。"""

    def __init__(self) -> None:
        self.samples: deque[tuple[float, int]] = deque()
        self.key: Optional[tuple[str, str, str, int]] = None
        self.eta: Optional[float] = None

    def record(self, now: float, done: int, total: int,
               key: tuple[str, str, str, int], *, show_eta: bool) -> None:
        if key != self.key or (self.samples and done < self.samples[-1][1]):
            self.samples.clear()
        self.key = key
        self.samples.append((now, done))
        cutoff = now - _ETA_WINDOW
        while self.samples and self.samples[0][0] < cutoff:
            self.samples.popleft()
        self.eta = self._estimate(total, show_eta)

    def _estimate(self, total: int, show_eta: bool) -> Optional[float]:
        if not show_eta or total <= 0 or len(self.samples) < 2:
            return None
        t0, d0 = self.samples[0]
        t1, d1 = self.samples[-1]
        if t1 <= t0 or d1 <= d0:
            return None
        return max(0.0, (total - d1) / ((d1 - d0) / (t1 - t0)))


class TaskSnapshot(TypedDict):
    """任务快照（URI / WebView / CLI 共用的唯一 schema）。

    **全部键必填**：唯一的构造点 :meth:`TaskManager.snapshot` 每次都填满
    全部字段；声明成 ``total=False`` 会把「键一定在」的事实瞒掉 —— 消费方
    既拿不到保证，静态检查还会逐个报「键可能缺失」。
    """
    id: str
    kind: str
    key: str
    title: str
    state: str
    phase: str
    mode: str
    done: int
    total: int
    current: str
    eta: Optional[float]
    stages: list[TaskStage]
    message: str
    logs: list[str]
    error: str
    files: dict[str, str]
    started_at: float
    finished_at: float
    elapsed: float
    persistent: bool


def _has_product(task: "Task") -> bool:
    return bool(task.files) or task.product_size > 0


class Task:
    """一个任务的句柄：状态由 :class:`TaskManager` 持有并加锁。"""

    def __init__(self, manager: "TaskManager", task_id: str, kind: str,
                 key: str, *, title: str = "", persistent: bool = False,
                 web: bool = False, render: bool = True,
                 owner: Any = None) -> None:
        self._manager: "TaskManager" = manager
        self.id: str = task_id
        self.kind: str = kind
        self.key: str = key
        self.title: str = title
        self.persistent: bool = bool(persistent)
        self.web: bool = bool(web)
        self.owner: Any = owner             # 创建者身份（派生 token 用）
        self._deleted: bool = False         # 已请求删除（列表/查询隐藏，收尾清理）
        self.state: TaskState = TaskState.PENDING
        self.phase: str = ""
        self.mode: str = "count"
        self.done: int = 0
        self.total: int = 0
        self.current: str = ""
        self._lanes: dict[int, TaskStage] = {}
        self._speed: dict[int, _LaneSpeed] = {}
        self.message: str = ""
        self.logs: list[str] = []
        self.error: str = ""
        self.files: dict[str, str] = {}
        self.started_at: float = 0.0
        self.finished_at: float = 0.0
        self.started_wall: float = 0.0
        self.finished_wall: float = 0.0
        self.last_access_wall: float = 0.0
        self.product_size: int = 0
        self.last_progress_at: float = time.monotonic()

        self._thread: Optional[threading.Thread] = None
        self._cancel: threading.Event = threading.Event()
        self._owned_tokens: list[Any] = []
        self._render_enabled: bool = bool(render)
        self._render: Optional[ProgressSink] = None
        self._has_disk: bool = False

    # ---- 视图 / 进度 ----

    @property
    def snapshot(self) -> TaskSnapshot:
        return self._manager.snapshot(self)

    @property
    def sink(self) -> ProgressSink:
        """任务进度入口：写状态 + 转发渲染（不会结束任务）。"""
        return self._emit

    def _emit(self, p: Progress) -> None:
        self._manager._record(self, p)

    def stage(self, title: str = "", total: int = 0, **kw: Any) -> Stage:
        """任务内的阶段进度：``with task.stage("下载", total=n) as st: ...``"""
        return Stage(self.sink, title, total, **kw)

    def adopt_token(self, token: Any) -> None:
        """接管一枚**外部派生**的子 token（收尾时统一 revoke）。"""
        if token is None:
            return
        with self._manager._lock:
            self._owned_tokens.append(token)

    def check_cancel(self) -> None:
        if self._cancel.is_set():
            raise TaskCancelled(f"任务已取消：{self.kind}:{self.key}")

    def touch(self) -> None:
        self.last_progress_at = time.monotonic()

    # ---- 工作目录 ----

    def temp_dir(self, name: str = "") -> Path:
        """运行期私有目录（任务结束 / 失败 / 取消时删除）。"""
        return self._manager._work_dir(self, "temp", name)

    def product_path(self, name: str = "") -> Path:
        """产物路径（**不创建目录**：只读查询 / 清理 / 包含性校验用）。"""
        base = self._manager._root_path() / "product" / self.kind / self.id
        return base / name if name else base

    def product_dir(self, name: str = "") -> Path:
        """产物目录（写入用；成功后保留，随产物 TTL 清理）。"""
        return self._manager._work_dir(self, "product", name)

    def add_file(self, name: str, path: str | Path) -> Path:
        """登记一个产物（必须在 ``product_dir`` 内）；收尾后写入快照。"""
        p = Path(path)
        base = self.product_path().resolve()
        try:
            p.resolve().relative_to(base)
        except ValueError:
            raise ValueError(
                f"任务产物必须位于 product 目录：{p}") from None
        with self._manager._lock:
            self.files[str(name)] = str(p)
        return p

    def copy_out(self, dest: str | Path) -> list[Path]:
        """把 product 下的产物**复制**到 ``dest``（不动 product）。

        - ``dest`` 是目录（已存在，或单文件以外的形态）→ 逐个复制进去；
        - 只有一个产物且 ``dest`` 带后缀 → 复制成该文件名。
        """
        src = self.product_path()
        if not src.is_dir():
            return []
        files = sorted(p for p in src.rglob("*") if p.is_file())
        if not files:
            return []
        dest = Path(dest).expanduser()
        as_dir = dest.is_dir() or (
            not dest.exists() and (len(files) != 1 or not dest.suffix))
        out: list[Path] = []
        if as_dir:
            dest.mkdir(parents=True, exist_ok=True)
            for f in files:
                target = dest / f.name
                if target.exists():
                    _log.warning("覆盖已存在的导出文件：%s", target)
                out.append(Path(shutil.copy2(f, target)))
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            out.append(Path(shutil.copy2(files[0], dest)))
        return out

    # ---- 产物活跃时间 ----

    def touch_product(self) -> None:
        """网页产物被访问时刷新活跃时间（TTL 从最后一次访问起算）。"""
        self._manager.touch_product(self)

    # ---- 身份 ----

    def derive_token(self, permissions: list[str],
                     ttl: Optional[float] = None) -> Any:
        """由创建者身份派生一个任务子 token（收尾自动 revoke）。

        TTL 会夹紧到父 token 的剩余寿命（网页 token 很短）；父未授权 /
        已过期 → ``None``，任务会以未授权失败，不越权。
        """
        if self.owner is None:
            return None
        from lectora.components.security.component import SecurityComponent
        from lectora.components.security import TokenKind
        sec = self._manager.session.get[SecurityComponent]()
        grants = sec.granted_subset(self.owner, permissions)
        skipped = [p for p in permissions if p not in grants]
        if skipped:
            _log.warning("任务 %s:%s 派生 token 跳过未授权权限：%s",
                         self.kind, self.key, skipped)
        if not grants:
            _log.warning("任务 %s:%s 的创建者不具备所需权限，派生为空",
                         self.kind, self.key)
            return None
        info = sec.lookup(self.owner)
        if info is None:
            _log.warning("任务 %s:%s 的创建者 token 未识别或已过期",
                         self.kind, self.key)
            return None
        if ttl is not None and info.expires_at > 0:
            remain = info.expires_at - time.time() - 1.0
            if remain <= 0:
                return None
            ttl = min(ttl, remain)
        tok = sec.derive(self.owner, grants, kind=TokenKind.EPHEMERAL,
                         name=None, ttl=ttl,
                         note=f"task {self.kind}:{self.key}")
        with self._manager._lock:
            self._owned_tokens.append(tok)
        return tok

    # ---- 等待 / 取消 ----

    def wait(self, timeout: Optional[float] = None) -> TaskSnapshot:
        """等任务结束（超时返回当前快照）。"""
        t = self._thread
        if t is not None and t is not threading.current_thread():
            try:
                t.join(timeout)
            except RuntimeError:
                # 另一个线程正在 submit：线程对象已挂上但尚未 start。
                pass
        return self.snapshot

    def cancel(self) -> bool:
        return self._manager.cancel(self)
