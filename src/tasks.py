# -*- coding: utf-8 -*-
"""统一任务门面：状态 / 进度 / 工作目录 / 身份 / 取消 / 淘汰。

这里是**任务状态的唯一真源**。渲染仍归 :mod:`src.core.console`（``RichHub``），
本模块只负责：

- 生命周期：``create → submit → finish/fail/cancel``；
- 进度：``Task.sink`` 写状态并转发渲染；``Task.stage`` 复用 ``Stage`` 的
  多级进度与节流；
- 工作目录：``tasks/temp/<kind>/<id>``（随任务删除）与
  ``tasks/product/<kind>/<id>``（产物，按 TTL / 体积上限保留）；
- 元数据：``tasks/index.json`` 记录仍持有目录的任务，进程重启后产物仍有归属；
- 身份：``Task.derive_token`` 派生最小权限子 token，收尾统一回收；
- 淘汰：结束态 TTL + 容量；运行中心跳判僵尸；``persistent`` 任务豁免。

所有可调策略来自 :class:`TaskPolicy`（TTL / 容量 / 心跳 / 日志上限 / 体积 /
宽限 / 清理周期）。默认值只存在于 ``src.core.config.FIELDS``：本模块不写死
任何生命周期数值，缺失配置时经 :func:`default_task_policy` 惰性读取。

**分层约束**：本模块只能依赖标准库与 ``src.core.console``。
``AppContext`` / ``SecurityManager`` / ``core.config`` 一律在方法内惰性导入，
避免与 ``pipeline`` / ``content`` / ``module`` 形成循环。
"""
from __future__ import annotations
from .core.session import Session

import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional, TypedDict

from .core.console import (Progress, ProgressSink, Stage, get_logger,
                           get_rich_hub)

if TYPE_CHECKING:
    from .core.config import AppConfig

_log = get_logger("tasks")

_ZONES = ("temp", "product")
_INDEX_FILE = "index.json"


class TaskCancelled(RuntimeError):
    """任务被取消（协作式：只在 ``check_cancel`` 检查点抛出）。"""


class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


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


@dataclass(frozen=True)
class TaskPolicy:
    """任务生命周期策略（字段全部必填：默认值只来自 ``FIELDS``）。"""

    task_ttl: float
    max_tasks: int
    stale_after: float
    log_limit: int
    product_ttl: float
    web_product_ttl: float
    product_max_size: int
    orphan_grace: float
    sweep_interval: float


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


def default_task_policy() -> TaskPolicy:
    """从配置字段默认值组装策略（唯一来源：``core.config.FIELDS``）。"""
    from .core.config import FIELD_BY_PATH

    def default(key: str) -> Any:
        return FIELD_BY_PATH[("tasks", key)].default

    return TaskPolicy(
        task_ttl=float(default("task-ttl")),
        max_tasks=int(default("max-tasks")),
        stale_after=float(default("stale-after")),
        log_limit=int(default("log-limit")),
        product_ttl=float(default("product-ttl")),
        web_product_ttl=float(default("web-product-ttl")),
        product_max_size=int(default("product-max-size")),
        orphan_grace=float(default("orphan-grace")),
        sweep_interval=float(default("sweep-interval")),
    )


def task_policy_from_config(config: Optional["AppConfig"]) -> Optional[TaskPolicy]:
    if config is None:
        return None
    tasks = config.snapshot.tasks
    return TaskPolicy(
        task_ttl=float(tasks.task_ttl),
        max_tasks=int(tasks.max_tasks),
        stale_after=float(tasks.stale_after),
        log_limit=int(tasks.log_limit),
        product_ttl=float(tasks.product_ttl),
        web_product_ttl=float(tasks.web_product_ttl),
        product_max_size=int(tasks.product_max_size),
        orphan_grace=float(tasks.orphan_grace),
        sweep_interval=float(tasks.sweep_interval),
    )


# =========================================================================== #
# 目录
# =========================================================================== #

def tasks_root() -> Path:
    """任务根目录：``Session.tasks_dir``（配置 ``tasks.dir``）。

    完全没有 Session（单测）时退回系统临时目录。
    """
    try:
        from .core.session import current
        sess = current()
    except Exception:
        return Path(tempfile.gettempdir()) / "reader-tasks"

    return Path(sess.tasks_dir)


def task_root(zone: str, kind: str, task_id: str) -> Path:
    """``tasks/<zone>/<kind>/<task-id>``（zone ∈ temp / product）。"""
    if zone not in _ZONES:
        raise ValueError(f"未知任务分区：{zone!r}（可选：{', '.join(_ZONES)}）")
    return tasks_root() / zone / kind / task_id


def _wall_to_mono(wall: float, now_wall: float, now_mono: float) -> float:
    """wall 时间 → 当前进程的 monotonic（仅用于排序 / elapsed 展示）。"""
    if wall <= 0:
        return 0.0
    return max(0.0, now_mono - (now_wall - wall))


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    continue
    except OSError:
        return total
    return total


def _safe_segment(value: str) -> bool:
    """索引里的 kind / id 会拼进路径，必须拒绝分隔符与 ``..``。"""
    return (bool(value) and value not in (".", "..")
            and "/" not in value and "\\" not in value)


def _has_product(task: "Task") -> bool:
    return bool(task.files) or task.product_size > 0


# =========================================================================== #
# Task
# =========================================================================== #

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
        self.state: TaskState = TaskState.PENDING
        self.phase: str = ""
        self.done: int = 0
        self.total: int = 0
        self.current: str = ""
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
        from .security import TokenKind
        sec = Session.current().security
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
    """进程级任务表：创建 / 执行 / 进度 / 收尾 / 淘汰 / 元数据持久化。"""

    def __init__(self, root: str | Path | None = None, *,
                 policy: Optional[TaskPolicy] = None,
                 render: bool = True) -> None:
        self._root: Optional[Path] = (Path(root).expanduser()
                                      if root is not None else None)
        self._render_default: bool = bool(render)
        self._tasks: dict[tuple[str, str], Task] = {}
        self._finished_at: dict[tuple[str, str], float] = {}
        self._lock: threading.RLock = threading.RLock()
        self._index_lock: threading.RLock = threading.RLock()
        self._last_sweep_wall: float = 0.0
        self._sweeper: Optional[threading.Thread] = None
        self._stop_sweeper: threading.Event = threading.Event()
        self._closing: bool = False

        if policy is None:
            from .core.session import maybe_current
            sess = maybe_current()
            config = sess.config if sess is not None else None
            policy = task_policy_from_config(config) or default_task_policy()
        self.policy: TaskPolicy = policy

        self._persist_enabled: bool = (root is not None
                                       or self._session_present())
        if self._persist_enabled:
            self._load_index()
        # 构造不清理：只读命令（tasks list/info）不能因为 new 一个 manager
        # 就删产物。需要清理的调用方显式 cleanup(force_sweep=True)。

    # ---- 基础 ----

    def _root_path(self) -> Path:
        return self._root if self._root is not None else tasks_root()

    @property
    def root(self) -> Path:
        """任务根目录（``tasks/``）。"""
        return self._root_path()

    @property
    def _index_path(self) -> Path:
        return self._root_path() / _INDEX_FILE

    @staticmethod
    def _session_present() -> bool:
        try:
            from .core.session import maybe_current
            return maybe_current() is not None
        except Exception:
            return False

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
        try:
            raw = json.loads(self._index_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            _log.warning("任务索引无法读取，按空表启动：%s", e)
            return

        items = raw.get("tasks") if isinstance(raw, dict) else None
        if not isinstance(items, list):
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
                    task.started_at = _wall_to_mono(
                        task.started_wall, now_wall, now_mono)
                    task.finished_at = _wall_to_mono(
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
        files: dict[str, str] = {}
        try:
            base_resolved = base.resolve()
        except OSError:
            base_resolved = base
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

    def _should_persist(self, task: Task) -> bool:
        return (task._has_disk or bool(task.files)
                or task.product_size > 0)

    def _write_index(self) -> None:
        if not self._persist_enabled:
            return
        with self._index_lock:
            with self._lock:
                metas = [self._meta(t) for t in self._tasks.values()
                         if self._should_persist(t)]
            metas.sort(key=lambda m: (m.get("finished_wall") or 0.0,
                                      m.get("kind") or "",
                                      m.get("key") or ""))
            path = self._index_path
            tmp_path: Optional[str] = None
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_path = tempfile.mkstemp(
                    prefix=path.name + ".", suffix=".tmp",
                    dir=str(path.parent))
                with os.fdopen(fd, "w", encoding="utf-8",
                               newline="\n") as f:
                    json.dump({"version": 1, "tasks": metas}, f,
                              ensure_ascii=False, indent=2)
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
            if old is not None and old.state in (TaskState.PENDING,
                                                 TaskState.RUNNING):
                return old
            old_dirs: list[Path] = []
            if old is not None:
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
            return self._tasks.get((kind, key))

    def find(self, key: str) -> Optional[Task]:
        """按 key 跨类型查（WebView 只给章节 rel 时用）；运行中优先。"""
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
            task.started_wall = time.time()
            task.last_progress_at = task.started_at
            thread = threading.Thread(
                target=self._run, args=(task, fn), daemon=True,
                name=f"task-{task.kind}-{task.id}")
            task._thread = thread
        thread.start()
        self._write_index()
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
        product_dir = task.product_path()
        size = _dir_size(product_dir) if state is TaskState.DONE else 0

        with self._lock:
            if task.state in (TaskState.DONE, TaskState.ERROR,
                              TaskState.CANCELLED) and task.finished_at:
                return
            if task.state is TaskState.CANCELLED and state is TaskState.DONE:
                state = TaskState.CANCELLED   # 取消后正常返回 → 仍是取消
            task.state = state
            task.finished_at = time.monotonic()
            task.finished_wall = time.time()
            task.error = error or task.error
            task.product_size = size if state is TaskState.DONE else 0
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
                Session.current().security.revoke(tok)
            except Exception:
                pass
        _rmtree(temp_dir)
        if state is not TaskState.DONE:
            _rmtree(product_dir)
        task._has_disk = product_dir.is_dir()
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

    def expired_keys(self, now: Optional[float] = None,
                     now_wall: Optional[float] = None) -> set[tuple[str, str]]:
        """只读预览：哪些任务会因 TTL / 心跳超时被 ``cleanup`` 删除。"""
        now_mono = time.monotonic() if now is None else now
        now_wall = time.time() if now_wall is None else now_wall
        out: set[tuple[str, str]] = set()
        with self._lock:
            for key, task in self._tasks.items():
                if task.state in (TaskState.PENDING, TaskState.RUNNING):
                    if (not task.persistent
                            and self.policy.stale_after > 0
                            and now_mono - task.last_progress_at
                            > self.policy.stale_after):
                        out.add(key)
                    continue
                finished = self._finished_at.get(key, task.finished_at)
                if _has_product(task):
                    ttl = (self.policy.web_product_ttl if task.web
                           else self.policy.product_ttl)
                    anchor = max(task.finished_wall, task.last_access_wall)
                    if ttl > 0 and now_wall - anchor > ttl:
                        out.add(key)
                elif (self.policy.task_ttl > 0 and finished
                      and now_mono - finished > self.policy.task_ttl):
                    out.add(key)
        return out

    def cleanup(self, now: Optional[float] = None,
                now_wall: Optional[float] = None,
                force_sweep: bool = False) -> int:
        """回收结束态任务、过期产物与孤儿目录；返回清掉的任务数。"""
        now_mono = time.monotonic() if now is None else now
        now_wall = time.time() if now_wall is None else now_wall
        drop: list[Task] = []
        stale: list[Task] = []

        with self._lock:
            for key, task in list(self._tasks.items()):
                if task.state in (TaskState.PENDING, TaskState.RUNNING):
                    if (not task.persistent
                            and self.policy.stale_after > 0
                            and now_mono - task.last_progress_at
                            > self.policy.stale_after):
                        stale.append(task)
                    continue
                finished = self._finished_at.get(key, task.finished_at)
                if _has_product(task):
                    ttl = (self.policy.web_product_ttl if task.web
                           else self.policy.product_ttl)
                    anchor = max(task.finished_wall, task.last_access_wall)
                    if ttl > 0 and now_wall - anchor > ttl:
                        drop.append(task)
                elif (self.policy.task_ttl > 0 and finished
                      and now_mono - finished > self.policy.task_ttl):
                    drop.append(task)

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
            if self.policy.max_tasks > 0:
                overflow = len(self._tasks) - self.policy.max_tasks
                if overflow > 0:
                    ended = sorted(
                        (t for t in self._tasks.values()
                         if t.state not in (TaskState.PENDING, TaskState.RUNNING)
                         and not t.persistent and not _has_product(t)),
                        key=lambda t: t.finished_at)
                    for task in ended[:overflow]:
                        key = (task.kind, task.key)
                        if self._tasks.pop(key, None) is task:
                            self._finished_at.pop(key, None)
                            drop.append(task)

            # 总体积上限：按完成时间从旧到新淘汰
            limit = self.policy.product_max_size
            if limit > 0:
                product_tasks = [t for t in self._tasks.values()
                                 if _has_product(t)]
                total = sum(max(0, t.product_size) for t in product_tasks)
                if total > limit:
                    for task in sorted(product_tasks,
                                       key=lambda t: t.finished_wall):
                        if total <= limit:
                            break
                        key = (task.kind, task.key)
                        if self._tasks.pop(key, None) is task:
                            self._finished_at.pop(key, None)
                            drop.append(task)
                        total -= max(0, task.product_size)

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
        temp_root = self._root_path() / "temp"
        if not temp_root.is_dir():
            return
        with self._lock:
            live = {(t.kind, t.id) for t in self._tasks.values()}
        cutoff = now_wall - ttl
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

    def _prune_product_orphans(self, now_wall: float) -> None:
        """清理索引里没有归属、且超过宽限期的 product 目录。"""
        cutoff_span = max(self.policy.product_ttl,
                          self.policy.orphan_grace)
        if cutoff_span <= 0:
            return
        product_root = self._root_path() / "product"
        if not product_root.is_dir():
            return
        with self._lock:
            known = {(t.kind, t.id) for t in self._tasks.values()}
        cutoff = now_wall - cutoff_span
        for path in product_root.glob("*/*"):
            if not path.is_dir():
                continue
            if (path.parent.name, path.name) in known:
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
                    _append_log(task, p.message, self.policy.log_limit)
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


def _rmtree(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
    except OSError as e:
        _log.debug("清理任务目录失败 %s: %s", path, e)


__all__ = [
    "Task", "TaskManager", "TaskPolicy", "TaskMeta", "TaskSnapshot",
    "TaskState", "TaskCancelled", "default_task_policy",
    "tasks_root", "task_root", "task_policy_from_config",
]
