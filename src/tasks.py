# -*- coding: utf-8 -*-
"""统一任务门面：状态 / 进度 / 工作目录 / 身份 / 取消 / 淘汰。

这里是**任务状态的唯一真源**。渲染仍归 :mod:`src.core.console`（``RichHub``），
本模块只负责：

- 生命周期：``create → submit → finish/fail/cancel``；
- 进度：``Task.sink`` 写状态并转发渲染；``Task.stage`` 复用 ``Stage`` 的
  多级进度与节流；
- 工作目录：``tasks/temp/<kind>/<id>``（随任务删除）与
  ``tasks/product/<kind>/<id>``（产物，按 TTL 保留）；
- 身份：``Task.derive_token`` 派生最小权限子 token，收尾统一回收；
- 淘汰：结束态 TTL + 容量；运行中心跳判僵尸；``persistent`` 任务豁免。

**分层约束**：本模块只能依赖标准库与 ``src.core.console``。
``AppContext`` / ``SecurityManager`` 一律在方法内惰性导入，避免与
``pipeline`` / ``content`` / ``module`` 形成循环。
"""
from __future__ import annotations

import shutil
import tempfile
import threading
import time
import uuid
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Optional, TypedDict

from .core.console import (NullSink, Progress, ProgressSink, Stage, get_logger,
                           get_rich_hub)

_log = get_logger("tasks")

TASK_TTL = 30 * 60.0        # 结束态保留时长（秒）
MAX_TASKS = 200             # 任务表容量（运行中不计入淘汰）
STALE_AFTER = 3600.0        # 运行中任务多久没心跳算僵尸
LOG_LIMIT = 200             # 每个任务保留的日志条数

_ZONES = ("temp", "product")


class TaskCancelled(RuntimeError):
    """任务被取消（协作式：只在 ``check_cancel`` 检查点抛出）。"""


class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


class TaskSnapshot(TypedDict, total=False):
    """任务快照（URI / WebView / CLI 共用的唯一 schema）。"""
    id: str
    kind: str
    key: str
    title: str
    state: str
    phase: str
    done: int
    total: int
    current: str
    message: str
    logs: list[str]
    error: str
    files: dict[str, str]
    started_at: float
    finished_at: float
    elapsed: float
    persistent: bool


# =========================================================================== #
# 目录
# =========================================================================== #

def tasks_root() -> Path:
    """任务根目录。

    优先用 ``AppContext.tasks_dir``（配置 ``tasks``）；老环境没有该字段时
    退回项目根下的 ``tasks/``；完全没有 AppContext（单测）退回系统临时目录。
    """
    try:
        from .core.app_context import AppContext
        env = AppContext.current()
    except Exception:
        return Path(tempfile.gettempdir()) / "reader-tasks"

    root = getattr(env, "tasks_dir", None)
    if root is None:
        root = Path(env.data_dir).parent / "tasks"
    return Path(root)


def task_root(zone: str, kind: str, task_id: str) -> Path:
    """``tasks/<zone>/<kind>/<task-id>``（zone ∈ temp / product）。"""
    if zone not in _ZONES:
        raise ValueError(f"未知任务分区：{zone!r}（可选：{', '.join(_ZONES)}）")
    return tasks_root() / zone / kind / task_id


# =========================================================================== #
# Task
# =========================================================================== #

class Task:
    """一个任务的句柄：状态由 :class:`TaskManager` 持有并加锁。"""

    def __init__(self, manager: "TaskManager", task_id: str, kind: str,
                 key: str, *, title: str = "", persistent: bool = False,
                 render: bool = True, owner: Any = None) -> None:
        self._manager = manager
        self.id = task_id
        self.kind = kind
        self.key = key
        self.title = title
        self.persistent = bool(persistent)
        self.owner = owner                  # 创建者身份（派生 token 用）
        self.state = TaskState.PENDING
        self.phase = ""
        self.done = 0
        self.total = 0
        self.current = ""
        self.message = ""
        self.logs: list[str] = []
        self.error = ""
        self.files: dict[str, str] = {}
        self.started_at = 0.0
        self.finished_at = 0.0
        self.last_progress_at = time.monotonic()

        self._thread: Optional[threading.Thread] = None
        self._cancel = threading.Event()
        self._owned_tokens: list[Any] = []
        self._render_enabled = bool(render)
        self._render: Optional[ProgressSink] = None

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

    def product_dir(self, name: str = "") -> Path:
        """产物目录（成功后保留，随任务 TTL 清理）。"""
        return self._manager._work_dir(self, "product", name)

    def add_file(self, name: str, path: str | Path) -> Path:
        """登记一个产物（必须在 ``product_dir`` 内）；收尾后写入快照。"""
        p = Path(path)
        base = self.product_dir().resolve()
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
        src = self.product_dir()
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

    # ---- 身份 ----

    def derive_token(self, permissions: list[str],
                     ttl: Optional[float] = None) -> Any:
        """由创建者身份派生一个任务子 token（收尾自动 revoke）。

        TTL 会夹紧到父 token 的剩余寿命（网页 token 很短）；父未授权 /
        已过期 → ``None``，任务会以未授权失败，不越权。
        """
        if self.owner is None:
            return None
        from .security import TokenKind, get_default_security
        sec = get_default_security()
        grants = sec.granted_subset(self.owner, permissions)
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
                         prefix=f"tasks/{self.kind}", ttl=ttl,
                         note=f"task {self.kind}:{self.key}")
        with self._manager._lock:
            self._owned_tokens.append(tok)
        return tok

    # ---- 等待 / 取消 ----

    def wait(self, timeout: Optional[float] = None) -> TaskSnapshot:
        """等任务结束（超时返回当前快照）。"""
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
        return self.snapshot

    def cancel(self) -> bool:
        return self._manager.cancel(self)


# =========================================================================== #
# TaskManager
# =========================================================================== #

class TaskManager:
    """进程级任务表：创建 / 执行 / 进度 / 收尾 / 淘汰。"""

    def __init__(self, root: str | Path | None = None, *,
                 render: bool = True) -> None:
        self._root = Path(root).expanduser() if root is not None else None
        self._render_default = bool(render)
        self._tasks: dict[tuple[str, str], Task] = {}
        self._finished_at: dict[tuple[str, str], float] = {}
        self._lock = threading.RLock()

    # ---- 基础 ----

    def _root_path(self) -> Path:
        return self._root if self._root is not None else tasks_root()

    @property
    def root(self) -> Path:
        """任务根目录（``tasks/``）。"""
        return self._root_path()

    def _work_dir(self, task: Task, zone: str, name: str) -> Path:
        base = self._root_path() / zone / task.kind / task.id
        path = base / name if name else base
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ---- 创建 / 查询 ----

    def create(self, kind: str, key: str, *, title: str = "",
               token: Any = None, persistent: bool = False,
               render: Optional[bool] = None) -> Task:
        """建任务；同 ``(kind, key)`` 正在运行则复用，已结束则覆盖。"""
        kind = str(kind or "").strip()
        key = str(key or "").strip()
        if not kind or not key:
            raise ValueError("任务 kind / key 不能为空")
        if render is None:
            render = self._render_default

        with self._lock:
            self.cleanup()
            old = self._tasks.get((kind, key))
            if old is not None and old.state in (TaskState.PENDING,
                                                 TaskState.RUNNING):
                return old
            task = Task(self, uuid.uuid4().hex[:12], kind, key,
                        title=title, persistent=persistent, render=render,
                        owner=token)
            self._tasks[(kind, key)] = task
            self._finished_at.pop((kind, key), None)

        if render:
            task._render = self._make_render_sink(task)
        return task

    def get_or_create(self, kind: str, key: str, **kw: Any) -> Task:
        return self.create(kind, key, **kw)

    def get(self, kind: str, key: str) -> Optional[Task]:
        with self._lock:
            return self._tasks.get((kind, key))

    def find(self, key: str) -> Optional[Task]:
        """按 key 跨类型查（WebView 的 load-status 用）；运行中优先。"""
        with self._lock:
            matched = [t for (_, k), t in self._tasks.items() if k == key]
        if not matched:
            return None
        running = [t for t in matched
                   if t.state in (TaskState.PENDING, TaskState.RUNNING)]
        pool = running or matched
        return max(pool, key=lambda t: t.started_at)

    def list(self, *, kind: str = "", state: str = ""
             ) -> list[TaskSnapshot]:
        with self._lock:
            items = list(self._tasks.values())
        out = []
        for t in items:
            if kind and t.kind != kind:
                continue
            if state and t.state.value != state:
                continue
            out.append(self.snapshot(t))
        out.sort(key=lambda s: s.get("started_at", 0.0), reverse=True)
        return out

    # ---- 执行 ----

    def submit(self, task: Task, fn: Callable[[Task], Any]) -> Task:
        """后台执行 ``fn(task)``；返回 / 异常 / 取消都会自动收尾。"""
        with self._lock:
            if task.state is not TaskState.PENDING:
                raise RuntimeError(
                    f"任务已提交：{task.kind}:{task.key}")
            task.state = TaskState.RUNNING
            task.started_at = time.monotonic()
            task.last_progress_at = task.started_at
            thread = threading.Thread(
                target=self._run, args=(task, fn), daemon=True,
                name=f"task-{task.kind}-{task.id}")
            task._thread = thread
        thread.start()
        return task

    def _run(self, task: Task, fn: Callable[[Task], Any]) -> None:
        state, error = TaskState.DONE, ""
        try:
            fn(task)
            if task._cancel.is_set():
                state = TaskState.CANCELLED
        except TaskCancelled:
            state = TaskState.CANCELLED
        except BaseException as e:          # noqa: BLE001 —— 任务线程兜底
            state = TaskState.ERROR
            error = f"{type(e).__name__}: {e}"
            _log.debug("task failed %s:%s: %s", task.kind, task.key, e)
        self._finalize(task, state, error=error)

    # ---- 收尾 ----

    def finish(self, task: Task, *,
               files: Optional[dict[str, Path]] = None) -> None:
        self._finalize(task, TaskState.DONE, files=files)

    def fail(self, task: Task, error: str) -> None:
        self._finalize(task, TaskState.ERROR, error=error)

    def cancel(self, task: Task) -> bool:
        """请求取消（协作式）；已结束返回 ``False``。"""
        task._cancel.set()
        with self._lock:
            finished = task.state in (TaskState.DONE, TaskState.ERROR,
                                      TaskState.CANCELLED)
            running = task._thread is not None and task._thread.is_alive()
        if finished:
            return False
        if running:
            return True                      # 由 _run 收尾
        self._finalize(task, TaskState.CANCELLED)
        return True

    def _finalize(self, task: Task, state: TaskState, *,
                  files: Optional[dict[str, Path]] = None,
                  error: str = "") -> None:
        root = self._root_path()
        temp_dir = root / "temp" / task.kind / task.id
        product_dir = root / "product" / task.kind / task.id

        with self._lock:
            if task.state in (TaskState.DONE, TaskState.ERROR,
                              TaskState.CANCELLED) and task.finished_at:
                return
            if task.state is TaskState.CANCELLED and state is TaskState.DONE:
                state = TaskState.CANCELLED   # 取消后正常返回 → 仍是取消
            task.state = state
            task.finished_at = time.monotonic()
            task.error = error or task.error
            if files:
                base = product_dir.resolve()
                kept = dict(task.files)
                for name, path in files.items():
                    p = Path(path)
                    try:
                        p.resolve().relative_to(base)
                    except ValueError:
                        _log.warning("任务产物不在 product 内：%s", p)
                    kept[str(name)] = str(p)
                task.files = kept
            if state is not TaskState.DONE:
                task.files = {}
            self._finished_at[(task.kind, task.key)] = task.finished_at
            tokens = list(task._owned_tokens)
            task._owned_tokens.clear()
            render = task._render
            task._render = None

        # 锁外做 IO / 渲染，避免长事务
        if render is not None:
            try:
                render(Progress(phase="done"))
            except Exception:
                pass
        for tok in tokens:
            try:
                from .security import get_default_security
                get_default_security().revoke(tok)
            except Exception:
                pass
        _rmtree(temp_dir)
        if state is not TaskState.DONE:
            _rmtree(product_dir)

    # ---- 淘汰 ----

    def cleanup(self, now: Optional[float] = None) -> int:
        """回收结束态任务与僵尸运行任务；返回清掉的任务数。"""
        now = time.monotonic() if now is None else now
        drop: list[Task] = []
        stale: list[Task] = []

        with self._lock:
            for key, task in list(self._tasks.items()):
                if task.state in (TaskState.PENDING, TaskState.RUNNING):
                    if (not task.persistent
                            and now - task.last_progress_at > STALE_AFTER):
                        stale.append(task)
                    continue
                finished = self._finished_at.get(key, task.finished_at)
                if finished and now - finished > TASK_TTL:
                    drop.append(task)

            for task in stale:
                task.state = TaskState.ERROR
                task.error = task.error or "任务超时（无心跳）"
                task.finished_at = now
                self._finished_at[(task.kind, task.key)] = now

            # 容量：只淘汰已结束的，运行中 / persistent 不动
            live = [t for t in self._tasks.values()
                    if t.state not in (TaskState.DONE, TaskState.ERROR,
                                       TaskState.CANCELLED)]
            if len(self._tasks) > MAX_TASKS and len(live) < MAX_TASKS:
                ended = sorted(
                    (t for t in self._tasks.values()
                     if t.state not in (TaskState.PENDING, TaskState.RUNNING)
                     and not t.persistent),
                    key=lambda t: t.finished_at)
                keep = MAX_TASKS - len(live)
                for task in ended[:max(0, len(ended) - keep)]:
                    drop.append(task)
            dropped = []
            for task in drop:
                key = (task.kind, task.key)
                if self._tasks.get(key) is task:
                    del self._tasks[key]
                self._finished_at.pop(key, None)
                dropped.append(task)

        root = self._root_path()
        for task in dropped:
            _rmtree(root / "product" / task.kind / task.id)
        for task in stale:
            _rmtree(root / "temp" / task.kind / task.id)

        self._prune_orphans(now)
        return len(dropped)

    def _prune_orphans(self, now: float) -> None:
        """清理任务表里没有、且超过 TTL 的 temp 目录（崩溃残留）。"""
        temp_root = self._root_path() / "temp"
        if not temp_root.is_dir():
            return
        with self._lock:
            live = {(t.kind, t.id) for t in self._tasks.values()}
        cutoff = now - TASK_TTL
        for path in temp_root.glob("*/*"):
            if not path.is_dir():
                continue
            if (path.parent.name, path.name) in live:
                continue
            try:
                if path.stat().st_mtime > cutoff:
                    continue
            except OSError:
                continue
            _rmtree(path)

    # ---- 快照 ----

    def snapshot(self, task: Task) -> TaskSnapshot:
        with self._lock:
            end = task.finished_at or time.monotonic()
            elapsed = max(0.0, end - task.started_at) if task.started_at else 0.0
            return TaskSnapshot(
                id=task.id, kind=task.kind, key=task.key, title=task.title,
                state=task.state.value, phase=task.phase,
                done=task.done, total=task.total, current=task.current,
                message=task.message, logs=list(task.logs),
                error=task.error, files=dict(task.files),
                started_at=task.started_at, finished_at=task.finished_at,
                elapsed=round(elapsed, 3), persistent=task.persistent)

    # ---- 进度 ----

    def _record(self, task: Task, p: Progress) -> None:
        with self._lock:
            task.last_progress_at = time.monotonic()
            if p.phase == "info":
                if p.message:
                    task.message = p.message
                    _append_log(task, p.message)
            elif p.phase != "done" and int(getattr(p, "depth", 0) or 0) == 0:
                if p.phase:
                    task.phase = p.phase
                if p.done or p.bytes_done:
                    task.done = int(p.done or p.bytes_done)
                if p.total or p.bytes_total:
                    task.total = int(p.total or p.bytes_total)
                if p.current:
                    task.current = p.current
                if p.message:
                    task.message = p.message
                    _append_log(task, p.message)
            render = task._render

        if render is not None:
            try:
                render(p)                   # 渲染在锁外，避免拖住任务表
            except Exception:
                pass

    # ---- 渲染 ----

    @staticmethod
    def _make_render_sink(task: Task) -> Optional[ProgressSink]:
        try:
            hub = get_rich_hub()
        except Exception:
            return None
        if hub is None:
            return None
        try:
            # 用 key 而不是内部 id：源更新等场景的轨道名保持可读
            return hub.make_sink(f"{task.kind}:{task.key}")
        except Exception:
            return None


def _append_log(task: Task, message: str) -> None:
    stamp = time.strftime("%H:%M:%S")
    task.logs.append(f"{stamp} {message}")
    if len(task.logs) > LOG_LIMIT:
        del task.logs[:len(task.logs) - LOG_LIMIT]


def _rmtree(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
    except OSError as e:
        _log.debug("清理任务目录失败 %s: %s", path, e)


# =========================================================================== #
# 单例
# =========================================================================== #

_manager: Optional[TaskManager] = None
_manager_lock = threading.Lock()


def get_task_manager() -> TaskManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = TaskManager()
        return _manager


def reset_task_manager() -> None:
    """清空单例（仅供测试）。"""
    global _manager
    with _manager_lock:
        _manager = None


__all__ = [
    "TASK_TTL", "MAX_TASKS", "STALE_AFTER", "LOG_LIMIT",
    "Task", "TaskManager", "TaskSnapshot", "TaskState", "TaskCancelled",
    "tasks_root", "task_root", "get_task_manager", "reset_task_manager",
]
