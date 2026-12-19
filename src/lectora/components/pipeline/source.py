# -*- coding: utf-8 -*-
"""源更新：单源执行、多源并发、索引维护。"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, NotRequired, Optional, TypedDict

from lectora.components.content.vfs import VFS
from lectora.components.config.contracts import PipelineStepRaw
from lectora.typecheck import FreeDict
from lectora.utils.console import (Progress, ProgressSink, default_sink,
                            get_logger)
from lectora.utils.http import default_http
from lectora.utils.log_scope import tag_scope
from lectora.core.session import Session
from lectora.components.module import bundle as B
from lectora.components.module.bundle import Bundle
from lectora.components.module.context import ModuleContext
from lectora.components.module.policy import RetryPolicy
from lectora.components.plugin.view import PluginViewComponent
from lectora.components.resource.uri import UriRegistryComponent
from lectora.components.security import SecurityComponent, TokenLike
from lectora.components.task.manager import TaskComponent
from .executor import pmap
from .steps import build_steps, run_steps

if TYPE_CHECKING:
    from lectora.components.module.registry import ModuleRegistry

_log = get_logger("pipeline.source")


class SourceSpec(TypedDict):
    """单个数据源 dict 的已知键（sources.json 项，加上运行期附加键）。

    ``id`` 是 ``ns:bare`` 标识（``update_sources`` 结果表的键）；
    ``_bare_name`` 是裸名（写卷索引的 ``source`` 字段）；其余均可省。
    """
    id: str
    namespace: NotRequired[str]
    name: NotRequired[str]
    _bare_name: NotRequired[str]
    description: NotRequired[str]
    path: NotRequired[str]
    method: NotRequired[dict[str, Any]]
    pipeline: NotRequired[Optional[list[PipelineStepRaw]]]
    parallel: NotRequired[Optional[bool]]
    #: 单源更新的协作式取消时限（秒；0 = 不限）；运行期附加键。
    _timeout: NotRequired[float]

# 每源 token 的 TTL（秒）：源更新的常规时长 + 余量；过期只是兜底，
# 正常路径由 finally 主动 revoke。
_SOURCE_TOKEN_TTL = 6 * 3600.0


def source_permissions(ns: str, name: str) -> tuple[str, ...]:
    """源执行期（ephemeral token）的授权模式。

    读：``assets`` / ``content`` 全域；``cache`` 可写（data URI 落盘）。

    写限定在**本源自己的三个区域**（都落在 ``assets/local/`` 下）：

    - ``sources/<ns>:<name>/``：本源私有数据（constants 等）；
    - ``plugins/<ns>/``：插件级共享（跨源，如站点域名列表）；
    - ``modules/<ns>:*/``：本插件各模块区（如分包缓存）。模块 URI 的
      ``<ns>:<name>`` 是**一整段**，模式必须写 ``<ns>:*``——写成
      ``modules/<ns>/**`` 会因 ``<ns>`` 后多要求一个 ``/`` 而匹配不到。

    跨插件写入不给；调用点收敛在 ``download_source``。
    """
    return (
        "get://assets/**",
        "get://content/**",
        "open://assets/cache/**",
        f"json://assets/sources/{ns}:{name}/**",
        f"open://assets/sources/{ns}:{name}/**",
        f"json://assets/plugins/{ns}/**",
        f"open://assets/plugins/{ns}/**",
        f"json://assets/modules/{ns}:*/**",
        f"open://assets/modules/{ns}:*/**",
    )


def _source_key(source: SourceSpec) -> str:
    """结果表的键：``id`` 优先，回落 ``name``（直调形态常省 ``id``）。"""
    return str(source.get("id") or source.get("name") or "")


def _split_qualified(source: SourceSpec) -> tuple[str, str]:
    """从 source dict 拆出 ``(ns, name)``。

    - 显式 ``namespace`` 字段优先；
    - 否则若 ``name`` 形如 ``"ns:name"``，拆分；
    - 否则命名空间默认 ``"builtin"``。
    """
    ns = str(source.get("namespace") or "").strip()
    # 这里的 name 是**标识**（人读名不参与路由）
    name = str(source.get("id") or "").strip()
    if ns:
        return ns, name
    if ":" in name:
        left, _, right = name.partition(":")
        left, right = left.strip(), right.strip()
        if left and right:
            return left, right
    return "builtin", name


# --------------------------------------------------------------------------- #
# 单源
# --------------------------------------------------------------------------- #

def download_source(source: SourceSpec,
                    vfs_or_dir: VFS | str | Path, *,
                    sink: Optional[ProgressSink] = None,
                    lock_dir: Optional[Path] = None,
                    modules: "ModuleRegistry | None" = None,
                    task: Any = None,
                    parent_token: "TokenLike | None" = None,
                    jobs: int = 0,
                    ) -> tuple[int, int]:
    """执行单个源，返回 ``(目录数, 章节数)``。

    全程挂在该源的日志作用域里：装配（``build_steps``）、各模块内部，
    以及本函数打的开始 / 完成 INFO，都带 ``[ns:name]`` 前缀 —— 多源并行
    更新时每条日志都能看出出自哪个源。

    ``task``：任务门面句柄。给了就由任务持有进度 / 子 token / 取消点
    （token 收尾由任务统一 revoke）；不给则退回"自带 sink + 就地派生
    token"的老路径（直调 / 单测）。
    ``jobs``：组内并发的调用方上限（0 = 不限），透传给 ``run_steps``。
    """
    vfs = vfs_or_dir if isinstance(vfs_or_dir, VFS) else VFS(vfs_or_dir)
    # 已知键宽容校验（未知键放行；失败只记录、不改数据）
    from lectora.typecheck import check_meta
    check_meta(source, SourceSpec, where="source")
    pipeline_def = source.get("pipeline")
    if not pipeline_def:
        raise ValueError(f"源 {source.get('name')} 缺少 pipeline")

    ns, name = _split_qualified(source)
    with tag_scope(f"{ns}:{name}"):
        steps = build_steps(pipeline_def, modules=modules)

        sink_out: ProgressSink
        if task is not None:
            sink_out = task.sink
        elif sink is not None:
            sink_out = sink
        else:
            sink_out = default_sink(f"源 {source.get('name', '?')}")

        _log.debug("download_source path=%s steps=%d",
                   source.get("path"), len(steps))

        # 每源一个 ephemeral token：能读 assets / content，能写本源三区
        # （sources / plugins / modules，见 source_permissions）与 cache。
        # 有任务 → 由任务派生并统一回收；直调 → 就地派生 / finally 吊销。
        from lectora.components.security import TokenKind
        sec = Session.current().get[SecurityComponent]()
        sess = Session.current()
        if task is not None:
            token = task.derive_token(list(source_permissions(ns, name)),
                                      ttl=_SOURCE_TOKEN_TTL)
            if token is None:
                raise RuntimeError(
                    f"无法为源 {ns}:{name} 派生 token（调用者未授权）")
        else:
            if parent_token is None:
                raise RuntimeError(
                    f"源 {ns}:{name} 缺少调用方 token："
                    f"download_source 需要 task 或 parent_token")
            token = sec.derive(parent_token, list(source_permissions(ns, name)),
                               kind=TokenKind.EPHEMERAL,
                               name=None,
                               ttl=_SOURCE_TOKEN_TTL,
                               note=f"update:{ns}:{name}")

        ctx = ModuleContext(
            vfs=vfs, http=default_http(),
            registry=sess.get[UriRegistryComponent](),
            progress=sink_out, retry=RetryPolicy(), log=_log,
            params={},
            work_dir=str(source.get("path") or "").strip("/"),
            lock_dir=lock_dir,
            temp_dir=task.temp_dir() if task is not None else None,
            source_ns=ns,
            source_name=name,
            access_token=token,
            settings=sess.get[PluginViewComponent]().settings.load(ns),
        )
        initial = Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST})
        target = str(source.get("path") or "")
        _log.info("开始更新 path=%r", target)
        t0 = time.monotonic()
        try:
            run_steps(steps, ctx, initial=initial, jobs=jobs,
                      cancel=task.check_cancel if task is not None else None)
        finally:
            if task is None:
                sec = Session.current().get[SecurityComponent]()
                info = sec.lookup(token)
                if info is not None:
                    sec.revoke(info.name)
                sink_out(Progress(phase="done", message=""))

        n_dir, n_md = vfs.count(target)
        _log.info("更新完成 用时=%.1fs 目录=%d 章节=%d",
                  time.monotonic() - t0, n_dir, n_md)
        return n_dir, n_md


# --------------------------------------------------------------------------- #
# 多源并发
# --------------------------------------------------------------------------- #

def _can_parallel(source: SourceSpec, *,
                  modules: "ModuleRegistry | None" = None) -> bool:
    if source.get("parallel") is False:
        return False
    try:
        steps = build_steps(source.get("pipeline") or [], modules=modules)
    except Exception:
        return False
    return all(not m.manifest.parallel.exclusive for m, _ in steps)


def update_sources(sources: list[SourceSpec],
                   content_dir_or_vfs: VFS | str | Path, *,
                   jobs: int = 2,
                   lock_dir: Optional[Path] = None,
                   modules: "ModuleRegistry | None" = None,
                   parent_token: "TokenLike | None" = None,
                   ) -> dict[str, tuple[int, int, Optional[Exception | str]]]:
    """逐源更新（可并行的并发跑），返回 ``{源名: (目录数, 章节数, 原因)}``。

    每源一个 Task（key = 源 qualified name）：进度、子 token、取消点都归
    任务；``jobs`` 限制同时跑多少个源，同时作为组内并发的上限透传下去。
    逐源失败不抛异常、不影响其它源；收尾汇总里点名失败源。
    """
    vfs = (content_dir_or_vfs if isinstance(content_dir_or_vfs, VFS)
           else VFS(content_dir_or_vfs))
    if parent_token is None:
        raise RuntimeError("update_sources 缺少调用方 token（parent_token）")
    mgr = Session.current().get[TaskComponent]()
    tasks: list[Any] = []
    tasks_lock = threading.Lock()

    parallel: list[SourceSpec] = []
    serial: list[SourceSpec] = []
    for s in sources:
        (parallel if _can_parallel(s, modules=modules) else serial).append(s)

    _log.info("批量更新开始：共 %d 个源（并行 %d / 串行 %d），并行度 %d",
              len(sources), len(parallel), len(serial), jobs)
    t0 = time.monotonic()

    results: dict[str, tuple[int, int, Optional[Exception | str]]] = {}
    lock = threading.Lock()

    def _run_one(
            s: SourceSpec,
    ) -> tuple[int, int, Optional[Exception | str]]:
        sid = _source_key(s)
        task = mgr.create("source", sid, title=f"更新 {sid}",
                          token=parent_token, render=True)
        box: dict[str, tuple[int, int]] = {}

        def _fn(t: Any) -> None:
            box["n"] = download_source(
                s, vfs, task=t, lock_dir=lock_dir, modules=modules,
                parent_token=parent_token, jobs=jobs)

        with tasks_lock:
            tasks.append(task)
        mgr.submit(task, _fn)

        # timeout 只能尽力而为：到点置取消标志，任务在检查点退出；
        # 卡在单次请求里的源要等该请求返回（线程无法安全强杀）。
        timeout = float(s.get("_timeout") or 0)
        snap = task.wait(timeout if timeout else None)
        if timeout and snap.get("state") == "running":
            task.cancel()
            snap = task.wait()
            err = f"超时（{timeout:g}s）"
            _log.warning("源 %s %s", sid, err)
            return (0, 0, err)

        if snap.get("state") == "done" and "n" in box:
            return (*box["n"], None)
        err = RuntimeError(snap.get("error") or snap.get("state") or "更新失败")
        _log.warning("源 %s 更新失败：%s", sid, err)
        _log.debug("source %s 失败详情", sid, exc_info=True)
        return (0, 0, err)

    try:
        if parallel:
            n = max(1, min(int(jobs), len(parallel)))
            outcomes = pmap(parallel, _run_one, n, name="lgqm-src")
            with lock:
                for s, res in zip(parallel, outcomes):
                    # _run_one 自己已把业务失败折成 (0, 0, err)；这里只剩
                    # 「任务都建不起来」之类的意外，同样按失败源记账。
                    results[_source_key(s)] = (
                        (0, 0, str(res)) if isinstance(res, BaseException)
                        else res)

        for s in serial:
            results[_source_key(s)] = _run_one(s)
    except KeyboardInterrupt:
        with tasks_lock:
            for t in list(tasks):
                t.cancel()
        raise

    failed = sorted(n for n, (_d, _m, e) in results.items() if e is not None)
    _log.info("批量更新结束：成功 %d 失败 %d，用时 %.1fs%s",
              len(results) - len(failed), len(failed), time.monotonic() - t0,
              f"；失败源：{'、'.join(failed)}" if failed else "")
    return results


# --------------------------------------------------------------------------- #
# 索引维护
# --------------------------------------------------------------------------- #

def write_index_if_missing(source: SourceSpec,
                           vfs_or_dir: VFS | str | Path) -> None:
    vfs = (vfs_or_dir if isinstance(vfs_or_dir, VFS)
           else VFS(vfs_or_dir))
    rel = str(source.get("path") or "").strip("/")
    if vfs.exist(rel):
        return
    bare = str(source.get("_bare_name") or source.get("id") or "")
    desc = str(source.get("description", "") or "")
    data: FreeDict = {
        "type": "volume",
        "title": desc or bare,
        "source": bare,
        "body": "",
    }
    vfs.update(rel, data, force=True)


def ensure_root_index(content_dir_or_vfs: VFS | str | Path) -> None:
    vfs = (content_dir_or_vfs if isinstance(content_dir_or_vfs, VFS)
           else VFS(content_dir_or_vfs))
    if vfs.exist(""):
        return
    vfs.update("", {
        "type": "volume",
        "title": "临高启明",
        "description": "临高启明相关公开资料与论坛旧帖",
        "body": "",
    }, force=True)


__all__ = [
    "SourceSpec", "download_source", "update_sources",
    "write_index_if_missing", "ensure_root_index",
    "source_permissions",
]
