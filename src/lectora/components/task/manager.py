# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""进程级任务表：创建 / 执行 / 进度 / 收尾 / 淘汰 / 元数据持久化。

**分层约束**：只能依赖标准库、``lectora.utils.console`` 与同包模块。
``SecurityManager`` / ``lectora.components.config`` 一律在方法内惰性导入，
避免与 ``pipeline`` / ``content`` / ``module`` 形成循环。
"""
from __future__ import annotations

import contextvars
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from lectora.core.session import SessionBound
from lectora.utils.console import (Progress, ProgressSink, get_logger,
                                   get_rich_hub, resolve_mode)
from .index import (_INDEX_FILE, TaskMeta, meta_from_task, read_records,
                    should_persist, wall_to_mono, write_records)
from .model import (Task, TaskCancelled, TaskSnapshot, TaskStage, TaskState,
                    _LaneSpeed, _has_product)
from .paths import _ZONES, _dir_size, _rmtree, _safe_segment
from .policy import TaskPolicy

_log = get_logger("tasks")

_CURRENT_TASK: contextvars.ContextVar[Optional[Task]] = \
    contextvars.ContextVar("reader_task", default=None)

_TASK_LOG_HANDLER_MARK = "_reader_task_log_handler"


class _TaskLogHandler(logging.Handler):
    """把任务执行线程（及其继承上下文的子线程）的日志收进任务日志。"""

    def emit(self, record: logging.LogRecord) -> None:
        task = _CURRENT_TASK.get()
        if task is None:
            return
        try:
            msg = record.getMessage()
            if not msg:
                return
            name = record.name
            if name.startswith("reader."):
                name = name[len("reader."):]
            elif name == "reader":
                name = ""
            prefix = f"{record.levelname} [{name}] " if name \
                else f"{record.levelname} "
            mgr = task._manager
            with mgr._lock:
                if task._deleted or task.state in (
                        TaskState.DONE, TaskState.ERROR,
                        TaskState.CANCELLED):
                    return
                _append_log(task, prefix + msg, mgr.policy.log_limit)
        except Exception:
            pass


def _ensure_task_log_handler() -> None:
    logger = logging.getLogger("reader")
    if any(getattr(h, _TASK_LOG_HANDLER_MARK, False)
           for h in logger.handlers):
        return
    handler = _TaskLogHandler()
    handler.setLevel(logging.DEBUG)
    setattr(handler, _TASK_LOG_HANDLER_MARK, True)
    logger.addHandler(handler)
    try:
        from lectora.utils.log_scope import install
        install()
    except Exception:
        pass


def _stage_entry(p: Progress, depth: int) -> TaskStage:
    mode = resolve_mode(p)
    return TaskStage(
        depth=depth, phase=p.phase or "", title=p.title or "", mode=mode,
        done=int(p.done if mode == "count" else p.bytes_done),
        total=int(p.total if mode == "count" else p.bytes_total),
        current=p.current or "", eta=None,
    )


def _copy_stage(stage: TaskStage, eta: Optional[float] = None) -> TaskStage:
    return TaskStage(
        depth=stage["depth"], phase=stage["phase"], title=stage["title"],
        mode=stage["mode"], done=stage["done"], total=stage["total"],
        current=stage["current"], eta=eta,
    )


def _sync_phase(task: Task) -> None:
    lane = task._lanes.get(0)
    if lane is not None:
        task.phase = lane["title"] or lane["phase"] or task.phase


class TaskManager(SessionBound):
    """进程级任务表：创建 / 执行 / 进度 / 收尾 / 淘汰 / 元数据持久化。

    收尾时要吊销子 token，因此持有绑定后的会话环境。
    """

    def __init__(self, root: str | Path, policy: TaskPolicy, *,
                 render: bool = True) -> None:
        self._root: Path = Path(root).expanduser()
        self._render_default: bool = bool(render)
        self._tasks: dict[tuple[str, str], Task] = {}
        self._finished_at: dict[tuple[str, str], float] = {}
        self._lock: threading.RLock = threading.RLock()
        self._index_lock: threading.RLock = threading.RLock()
        self._last_sweep_wall: float = 0.0
        self._sweeper: Optional[threading.Thread] = None
        self._stop_sweeper: threading.Event = threading.Event()
        self._closing: bool = False

        self.policy: TaskPolicy = policy

        self._persist_enabled: bool = True
        self._load_index()
        # 构造不清理：只读命令（tasks list/info）不能因为 new 一个 manager
        # 就删产物。需要清理的调用方显式 cleanup(force_sweep=True)。

    # ---- 基础 ----

    def _root_path(self) -> Path:
        """任务根目录：构造期已固化，运行期不再回查环境。"""
        return self._root

    @property
    def root(self) -> Path:
        """任务根目录（``tasks/``）。"""
        return self._root_path()

    @property
    def _index_path(self) -> Path:
        return self._root_path() / _INDEX_FILE

    def task_root(self, zone: str, kind: str, task_id: str) -> Path:
        """``<root>/<zone>/<kind>/<task-id>``（zone ∈ temp / product）。"""
        if zone not in _ZONES:
            raise ValueError(
                f"未知任务分区：{zone!r}（可选：{', '.join(_ZONES)}）")
        return self._root_path() / zone / kind / task_id

    def close(self, *, timeout: float = 30.0) -> None:
        """停机：拒绝新任务 → 等在跑任务 → 超时取消 → 停 sweeper（幂等）。

        顺序刻意是「先拒绝、再等、最后取消」：``browse`` 关停时导出线程还在
        跑，直接取消会留下半截产物；等待超过 ``timeout`` 才协作式取消。
        """
        self._closing = True
        with self._lock:
            running = [t for t in self._tasks.values()
                       if t.state in (TaskState.PENDING, TaskState.RUNNING)]
        deadline = time.monotonic() + max(0.0, timeout)
        for task in running:
            remain = deadline - time.monotonic()
            if remain <= 0:
                break
            task.wait(remain)
        hard = time.monotonic() + 5.0
        for task in running:
            thread = task._thread
            if thread is not None and thread.is_alive():
                _log.warning("停机等待超时，取消任务 %s:%s",
                             task.kind, task.key)
                task.cancel()
                remain = hard - time.monotonic()
                if remain > 0:
                    task.wait(remain)
        self._stop_sweeper.set()
        sweeper = self._sweeper
        if sweeper is not None and sweeper is not threading.current_thread():
            sweeper.join(timeout=5.0)
        self._sweeper = None

    def _work_dir(self, task: Task, zone: str, name: str) -> Path:
        base = self._root_path() / zone / task.kind / task.id
        path = base / name if name else base
        path.mkdir(parents=True, exist_ok=True)
        task._has_disk = True
        self._write_index()
        return path

    # ---- 索引 ----

    def _load_index(self) -> None:
        items = read_records(self._index_path)
        if not items:
            return

        now_wall, now_mono = time.time(), time.monotonic()
        root = self._root_path()
        with self._lock:
            for item in items:
                if not isinstance(item, dict):
                    continue
                kind = str(item.get("kind") or "")
                key = str(item.get("key") or "")
                tid = str(item.get("id") or "")
                if not key or not _safe_segment(kind) or not _safe_segment(tid):
                    continue
                try:
                    state = TaskState(str(item.get("state") or ""))
                except ValueError:
                    continue

                product_dir = root / "product" / kind / tid
                temp_dir = root / "temp" / kind / tid
                if not product_dir.is_dir() and not temp_dir.is_dir():
                    continue

                if state in (TaskState.PENDING, TaskState.RUNNING):
                    # 进程退出时的半成品：产物不完整，不能继续提供下载。
                    _rmtree(temp_dir)
                    _rmtree(product_dir)
                    _log.info("任务中断：%s:%s（进程已退出）", kind, key)
                    continue

                try:
                    task = Task(self, tid, kind, key,
                                title=str(item.get("title") or ""),
                                persistent=bool(item.get("persistent")),
                                web=bool(item.get("web")), render=False)
                    task.state = state
                    task.started_wall = float(
                        item.get("started_wall") or 0.0)
                    task.finished_wall = float(
                        item.get("finished_wall") or 0.0)
                    task.last_access_wall = float(
                        item.get("last_access_wall") or 0.0)
                    task.started_at = wall_to_mono(
                        task.started_wall, now_wall, now_mono)
                    task.finished_at = wall_to_mono(
                        task.finished_wall, now_wall, now_mono)
                    task.last_progress_at = now_mono
                    task.files = self._restore_files(product_dir,
                                                     item.get("files"))
                    task.product_size = int(item.get("size") or 0)
                except (TypeError, ValueError, OSError):
                    continue
                if task.product_size <= 0 and product_dir.is_dir():
                    task.product_size = _dir_size(product_dir)
                task._has_disk = True
                self._tasks[(kind, key)] = task
                self._finished_at[(kind, key)] = task.finished_at

    def _restore_files(self, product_dir: Path,
                       raw: Any) -> dict[str, str]:
        out: dict[str, str] = {}
        if not isinstance(raw, dict):
            return out
        try:
            base = product_dir.resolve()
        except OSError:
            return out
        for name, rel in raw.items():
            if not isinstance(name, str) or not isinstance(rel, str):
                continue
            try:
                path = (product_dir / rel).resolve()
                path.relative_to(base)
            except (OSError, ValueError):
                continue
            if path.is_file():
                out[name] = str(path)
        return out

    def _meta(self, task: Task) -> TaskMeta:
        base = self._root_path() / "product" / task.kind / task.id
        return meta_from_task(task, base)

    def _write_index(self) -> None:
        if not self._persist_enabled:
            return
        with self._index_lock:
            with self._lock:
                metas = [self._meta(t) for t in self._tasks.values()
                         if not t._deleted and should_persist(t)]
            write_records(self._index_path, metas)

    # ---- 创建 / 查询 ----

    def create(self, kind: str, key: str, *, title: str = "",
               token: Any = None, persistent: bool = False,
               web: bool = False,
               render: Optional[bool] = None) -> Task:
        """建任务；同 ``(kind, key)`` 正在运行则复用，已结束则覆盖。

        停机中（``close()`` 之后）拒绝新任务：关停窗口里再起线程会撞上
        已经清空的环境。
        """
        if self._closing:
            raise RuntimeError("任务管理器已关闭：不再接受新任务")
        kind = str(kind or "").strip()
        key = str(key or "").strip()
        if not kind or not key:
            raise ValueError("任务 kind / key 不能为空")
        if render is None:
            render = self._render_default

        self.cleanup()
        with self._lock:
            old = self._tasks.get((kind, key))
            if (old is not None and not old._deleted
                    and old.state in (TaskState.PENDING, TaskState.RUNNING)):
                return old
            old_dirs: list[Path] = []
            if old is not None:
                if old._deleted:
                    # 旧任务已请求删除：它自己的收尾会清理目录，这里只换映射
                    pass
                else:
                    root = self._root_path()
                    old_dirs = [root / "temp" / old.kind / old.id,
                                root / "product" / old.kind / old.id]
                self._tasks.pop((kind, key), None)
                self._finished_at.pop((kind, key), None)
            task = Task(self, uuid.uuid4().hex[:12], kind, key,
                        title=title, persistent=persistent, web=web,
                        render=render, owner=token)
            self._tasks[(kind, key)] = task

        for path in old_dirs:
            _rmtree(path)
        if render:
            task._render = self._make_render_sink(task)
        self._write_index()
        return task

    def get_or_create(self, kind: str, key: str, **kw: Any) -> Task:
        return self.create(kind, key, **kw)

    def get(self, kind: str, key: str) -> Optional[Task]:
        with self._lock:
            task = self._tasks.get((kind, key))
            if task is None or task._deleted:
                return None
            return task

    def find(self, key: str) -> Optional[Task]:
        """按 key 跨类型查（WebView 只给章节 rel 时用）；运行中优先。"""
        with self._lock:
            matched = [t for (_, k), t in self._tasks.items()
                       if k == key and not t._deleted]
        if not matched:
            return None
        running = [t for t in matched
                   if t.state in (TaskState.PENDING, TaskState.RUNNING)]
        pool = running or matched
        return max(pool, key=lambda t: t.started_at)

    def list(self, *, kind: str = "", state: str = ""
             ) -> list[TaskSnapshot]:
        with self._lock:
            items = [t for t in self._tasks.values() if not t._deleted]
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

    def start(self, task: Task) -> Task:
        """把仅靠 ``Task.sink`` 上报进度的常驻任务标为运行中。"""
        with self._lock:
            if task._deleted:
                raise RuntimeError(f"任务已删除：{task.kind}:{task.key}")
            if task.state is TaskState.PENDING:
                now = time.monotonic()
                task.state = TaskState.RUNNING
                task.started_at = now
                task.started_wall = time.time()
                task.last_progress_at = now
        return task

    def submit(self, task: Task, fn: Callable[[Task], object]) -> Task:
        """后台执行 ``fn(task)``；返回 / 异常 / 取消都会自动收尾。"""
        with self._lock:
            if task._deleted:
                raise RuntimeError(f"任务已删除：{task.kind}:{task.key}")
            if task.state is not TaskState.PENDING:
                raise RuntimeError(
                    f"任务已提交：{task.kind}:{task.key}")
            task.state = TaskState.RUNNING
            task.started_at = time.monotonic()
            task.started_wall = time.time()
            task.last_progress_at = task.started_at
            thread = threading.Thread(
                target=self._run, args=(task, fn), daemon=True,
                name=f"task-{task.kind}-{task.id}")
            task._thread = thread
        thread.start()
        self._write_index()
        return task

    def _run(self, task: Task, fn: Callable[[Task], object]) -> None:
        _ensure_task_log_handler()
        state, error = TaskState.DONE, ""
        token = _CURRENT_TASK.set(task)
        try:
            try:
                fn(task)
                if task._cancel.is_set():
                    state = TaskState.CANCELLED
            except TaskCancelled:
                state = TaskState.CANCELLED
            except BaseException as e:      # noqa: BLE001 —— 任务线程兜底
                state = TaskState.ERROR
                error = f"{type(e).__name__}: {e}"
                _log.debug("task failed %s:%s: %s", task.kind, task.key, e)
            self._finalize(task, state, error=error)
        finally:
            _CURRENT_TASK.reset(token)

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

    def delete(self, kind: str, key: str) -> bool:
        """删除任务：结束态立即清记录与目录；运行态先协作式取消，收尾时清理。

        请求后任务立即从 ``get/find/list`` 隐藏；运行中的线程可能还在写目录，
        因此实际删目录与移除映射统一留到 :meth:`_finalize`。
        """
        pair = (kind, key)
        with self._lock:
            task = self._tasks.get(pair)
            if task is None or task._deleted:
                return False
            task._deleted = True
            active = task.state in (TaskState.PENDING, TaskState.RUNNING)
            unstarted = (task.state is TaskState.PENDING
                         and task._thread is None)
        if active:
            if unstarted:
                self._finalize(task, TaskState.CANCELLED)
            else:
                task._cancel.set()
            return True
        with self._lock:
            if self._tasks.get(pair) is task:
                self._tasks.pop(pair, None)
            self._finished_at.pop(pair, None)
        root = self._root_path()
        _rmtree(root / "temp" / kind / task.id)
        _rmtree(root / "product" / kind / task.id)
        self._write_index()
        return True

    def _finalize(self, task: Task, state: TaskState, *,
                  files: Optional[dict[str, Path]] = None,
                  error: str = "") -> None:
        root = self._root_path()
        temp_dir = root / "temp" / task.kind / task.id
        product_dir = task.product_path()
        deleted = task._deleted
        size = (_dir_size(product_dir)
                if state is TaskState.DONE and not deleted else 0)

        with self._lock:
            if task.state in (TaskState.DONE, TaskState.ERROR,
                              TaskState.CANCELLED) and task.finished_at:
                return
            if task.state is TaskState.CANCELLED and state is TaskState.DONE:
                state = TaskState.CANCELLED   # 取消后正常返回 → 仍是取消
            task.state = state
            task.current = ""
            task._lanes.clear()
            task._speed.clear()
            task.finished_at = time.monotonic()
            task.finished_wall = time.time()
            task.error = error or task.error
            task.product_size = size if state is TaskState.DONE else 0
            if files and not deleted:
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
            if state is not TaskState.DONE or deleted:
                task.files = {}
            pair = (task.kind, task.key)
            if deleted:
                if self._tasks.get(pair) is task:
                    self._tasks.pop(pair, None)
                    self._finished_at.pop(pair, None)
            else:
                self._finished_at[pair] = task.finished_at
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
        # 撤销只按名字区：先查回 token 的名字，再撤它自己的区（叶子 = 这一枚）
        for tok in tokens:
            try:
                from lectora.components.security.component import SecurityComponent

                sec = self.session.get[SecurityComponent]()
                info = sec.lookup(tok)
                if info is not None:
                    sec.revoke(info.name)
            except Exception:
                pass
        _rmtree(temp_dir)
        if state is not TaskState.DONE or deleted:
            _rmtree(product_dir)
        task._has_disk = product_dir.is_dir() and not deleted
        self._write_index()

    # ---- 产物活跃时间 ----

    def touch_product(self, task: Task) -> None:
        """网页产物被访问时刷新活跃时间；非网页任务不需要续期。"""
        if not task.web:
            return
        with self._lock:
            task.last_access_wall = time.time()
        self._write_index()

    # ---- 淘汰 ----

    def _remove_locked(self, tasks: list[Task]) -> list[Task]:
        """从任务表与完成时间表里摘掉任务；调用方须持 ``self._lock``。

        返回真正移除的对象，供调用方累计待回收目录。
        """
        removed: list[Task] = []
        for task in tasks:
            key = (task.kind, task.key)
            if self._tasks.pop(key, None) is task:
                self._finished_at.pop(key, None)
                removed.append(task)
        return removed

    def expired_keys(self, now: Optional[float] = None,
                     now_wall: Optional[float] = None) -> set[tuple[str, str]]:
        """只读预览：哪些任务会因 TTL / 心跳超时被 ``cleanup`` 删除。"""
        now_mono = time.monotonic() if now is None else now
        now_wall = time.time() if now_wall is None else now_wall
        with self._lock:
            drop, stale = self._select_expired(now_mono, now_wall)
        return {(t.kind, t.key) for t in drop + stale}

    def _select_expired(self, now_mono: float,
                        now_wall: float) -> tuple[list[Task], list[Task]]:
        """挑出 TTL / 心跳超时的任务（调用方须持 ``self._lock``）。

        返回 ``(要删的, 心跳超时判死的)``：后者只转成 ERROR 并回收 temp，
        产物仍按 TTL 走后续淘汰。
        """
        policy = self.policy
        drop: list[Task] = []
        stale: list[Task] = []
        for key, task in self._tasks.items():
            if task._deleted:
                continue
            if task.state in (TaskState.PENDING, TaskState.RUNNING):
                if (not task.persistent
                        and policy.stale_after > 0
                        and now_mono - task.last_progress_at
                        > policy.stale_after):
                    stale.append(task)
                continue
            finished = self._finished_at.get(key, task.finished_at)
            if _has_product(task):
                ttl = (policy.web_product_ttl if task.web
                       else policy.product_ttl)
                anchor = max(task.finished_wall, task.last_access_wall)
                if ttl > 0 and now_wall - anchor > ttl:
                    drop.append(task)
            elif (policy.task_ttl > 0 and finished
                  and now_mono - finished > policy.task_ttl):
                drop.append(task)
        return drop, stale

    def _select_overflow(self) -> list[Task]:
        """容量淘汰候选：无产物的结束态任务，按完成时间从旧到新。"""
        policy = self.policy
        if policy.max_tasks <= 0:
            return []
        overflow = len(self._tasks) - policy.max_tasks
        if overflow <= 0:
            return []
        ended = sorted(
            (t for t in self._tasks.values()
             if not t._deleted
             and t.state not in (TaskState.PENDING, TaskState.RUNNING)
             and not t.persistent and not _has_product(t)),
            key=lambda t: t.finished_at)
        return ended[:overflow]

    def _select_oversize(self) -> list[Task]:
        """总量超限时按完成时间从旧到新挑出要删的任务。"""
        limit = self.policy.product_max_size
        if limit <= 0:
            return []
        products = [t for t in self._tasks.values()
                    if not t._deleted and _has_product(t)]
        total = sum(max(0, t.product_size) for t in products)
        if total <= limit:
            return []
        out: list[Task] = []
        for task in sorted(products, key=lambda t: t.finished_wall):
            if total <= limit:
                break
            out.append(task)
            total -= max(0, task.product_size)
        return out

    def cleanup(self, now: Optional[float] = None,
                now_wall: Optional[float] = None,
                force_sweep: bool = False) -> int:
        """回收结束态任务、过期产物与孤儿目录；返回清掉的任务数。"""
        now_mono = time.monotonic() if now is None else now
        now_wall = time.time() if now_wall is None else now_wall

        with self._lock:
            drop, stale = self._select_expired(now_mono, now_wall)

            for task in stale:
                task.state = TaskState.ERROR
                task.error = task.error or "任务超时（无心跳）"
                task.finished_at = now_mono
                task.finished_wall = now_wall
                self._finished_at[(task.kind, task.key)] = now_mono

            for task in drop:
                key = (task.kind, task.key)
                if self._tasks.get(key) is task:
                    del self._tasks[key]
                self._finished_at.pop(key, None)

            # 容量：只淘汰无产物的结束态任务；产物由 TTL / 体积上限约束
            drop.extend(self._remove_locked(self._select_overflow()))

            # 总体积上限：按完成时间从旧到新淘汰
            drop.extend(self._remove_locked(self._select_oversize()))

        root = self._root_path()
        for task in drop:
            _rmtree(root / "product" / task.kind / task.id)
            _rmtree(root / "temp" / task.kind / task.id)
        for task in stale:
            _rmtree(root / "temp" / task.kind / task.id)

        due = force_sweep or (
            self.policy.sweep_interval > 0
            and now_wall - self._last_sweep_wall >= self.policy.sweep_interval)
        if due:
            self._prune_temp_orphans(now_wall)
            self._prune_product_orphans(now_wall)
            self._last_sweep_wall = now_wall

        if drop or stale or due:
            self._write_index()
        return len(drop)

    def _prune_temp_orphans(self, now_wall: float) -> None:
        """清理任务表里没有、且超过 TTL 的 temp 目录（崩溃残留）。"""
        ttl = self.policy.task_ttl
        if ttl <= 0:
            return
        with self._lock:
            live = {(t.kind, t.id) for t in self._tasks.values()}
        temp_root = self._root_path() / "temp"
        if not temp_root.is_dir():
            return
        cutoff = now_wall - ttl
        for path in temp_root.glob("*/*"):
            if not path.is_dir() or (path.parent.name, path.name) in live:
                continue
            try:
                if path.stat().st_mtime > cutoff:
                    continue
            except OSError:
                continue
            _rmtree(path)

    def _prune_product_orphans(self, now_wall: float) -> None:
        """清理索引里没有归属、且超过宽限期的 product 目录。"""
        span = max(self.policy.product_ttl, self.policy.orphan_grace)
        if span <= 0:
            return
        with self._lock:
            known = {(t.kind, t.id) for t in self._tasks.values()}
        product_root = self._root_path() / "product"
        if not product_root.is_dir():
            return
        cutoff = now_wall - span
        for path in product_root.glob("*/*"):
            if not path.is_dir() or (path.parent.name, path.name) in known:
                continue
            try:
                if path.stat().st_mtime > cutoff:
                    continue
            except OSError:
                continue
            _rmtree(path)

    def start_sweeper(self) -> None:
        """按 ``sweep_interval`` 启动后台清理（0 = 不启动）。"""
        interval = self.policy.sweep_interval
        if interval <= 0:
            return
        if self._sweeper is not None and self._sweeper.is_alive():
            return
        self._stop_sweeper.clear()

        def loop() -> None:
            while not self._stop_sweeper.wait(interval):
                try:
                    self.cleanup()
                except Exception as e:  # noqa: BLE001 —— 后台线程兜底
                    _log.debug("任务清理失败：%s", e)

        self._sweeper = threading.Thread(
            target=loop, daemon=True, name="task-sweeper")
        self._sweeper.start()

    # ---- 快照 ----

    def snapshot(self, task: Task) -> TaskSnapshot:
        with self._lock:
            end = task.finished_at or time.monotonic()
            elapsed = max(0.0, end - task.started_at) if task.started_at else 0.0
            stages = [
                _copy_stage(
                    task._lanes[d],
                    task._speed[d].eta if d in task._speed else None,
                )
                for d in sorted(task._lanes) if d > 0
            ]
            return TaskSnapshot(
                id=task.id, kind=task.kind, key=task.key, title=task.title,
                state=task.state.value, phase=task.phase, mode=task.mode,
                done=task.done, total=task.total, current=task.current,
                eta=task._speed[0].eta if 0 in task._speed else None,
                stages=stages, message=task.message, logs=list(task.logs),
                error=task.error, files=dict(task.files),
                started_at=task.started_at, finished_at=task.finished_at,
                elapsed=round(elapsed, 3), persistent=task.persistent)

    # ---- 进度 ----

    def _record(self, task: Task, p: Progress) -> None:
        with self._lock:
            now = time.monotonic()
            task.last_progress_at = now
            depth = int(getattr(p, "depth", 0) or 0)
            if p.phase == "info":
                if p.message:
                    task.message = p.message
                    _append_log(task, p.message, self.policy.log_limit)
            elif p.phase == "done":
                # current 只表示进行中的阶段，完成帧即清除。
                task.current = ""
                for d in [k for k in task._lanes if k >= depth]:
                    task._lanes.pop(d, None)
                for d in [k for k in task._speed if k >= depth]:
                    task._speed.pop(d, None)
                _sync_phase(task)
            else:
                entry = _stage_entry(p, depth)
                task._lanes[depth] = entry
                show_eta = depth > 0 if p.show_eta is None else bool(p.show_eta)
                speed = task._speed.setdefault(depth, _LaneSpeed())
                speed.record(
                    now, entry["done"], entry["total"],
                    (p.phase, p.title, entry["mode"], entry["total"]),
                    show_eta=show_eta,
                )
                if depth == 0:
                    task.mode = entry["mode"]
                    task.done = entry["done"]
                    task.total = entry["total"]
                    if p.phase:
                        task.phase = p.title or p.phase
                    task.current = p.current or ""
                    if p.message:
                        task.message = p.message
                        _append_log(task, p.message, self.policy.log_limit)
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


def _append_log(task: Task, message: str, limit: int) -> None:
    if limit <= 0:
        task.logs.clear()
        return
    stamp = time.strftime("%H:%M:%S")
    task.logs.append(f"{stamp} {message}")
    if len(task.logs) > limit:
        del task.logs[:len(task.logs) - limit]
