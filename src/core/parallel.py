# -*- coding: utf-8 -*-
"""并行策略与执行器：manifest 默认 + 步骤 ``params.parallel`` 覆盖。

``ParallelPolicy`` 只描述策略；:func:`pmap` 是唯一执行器，保证各调用点的
并发语义一致：保序、不早停、不吞 Ctrl-C。
"""
from __future__ import annotations

import queue
from dataclasses import dataclass
from typing import Any, Callable, Literal, Sequence, TypeAlias, TypeVar

from .log_scope import spawn

#: 沙箱可见：只有策略对象；``pmap`` 会起线程并读调用方上下文，插件用不上。
__safe__ = ["ParallelPolicy"]

_ParallelPolicyMode: TypeAlias = Literal["raw", "serial", "parallel"]

#: 复合 Bundle 的分派方式：``raw`` 整组交给模块，其余两种逐元素各调一次。
MODES = ("raw", "serial", "parallel")

_T = TypeVar("_T")
_R = TypeVar("_R")


@dataclass
class ParallelPolicy:
    """并行策略。

    - ``mode``：复合 Bundle 的分派方式（见 :data:`MODES`）。**必填**，没有
      默认值：分派意图必须由模块显式声明，不能靠缺省静默决定。单值输入时它
      不生效——只有上游产出组时才需要选择怎么吃。
    - ``workers``：组内并发上限。``0`` 表示不限，此时只受调用方 ``jobs`` 约束。
    - ``exclusive``：严格全局串行——该模块执行期间不允许与任何其它执行重叠
      （含别的源 / 别的 pipeline）。源级调度据此决定能不能并发跑整条管线，
      组内也不允许按 ``parallel`` 分派。
    """

    mode: _ParallelPolicyMode
    workers: int = 4
    exclusive: bool = False

    def is_raw(self) -> bool:
        return self.mode == "raw"

    def is_parallel(self) -> bool:
        return self.mode == "parallel"

    def worker_cap(self, jobs: int = 0) -> int:
        """两层限制取小；``0`` 表示不限（由调用方按分支数决定）。

        ``jobs`` 是调用方（命令行 / 任务）给的并发上限，``0`` / 负数 = 没给。
        """
        caps = [n for n in (_positive(self.workers), _positive(jobs)) if n]
        return min(caps) if caps else 0

    def errors(self) -> list[str]:
        """策略自身的非法项（装配期校验用）。"""
        errs: list[str] = []
        if self.mode not in MODES:
            errs.append(
                f"parallel.mode 非法: {self.mode!r}（可选 {', '.join(MODES)}）")
        try:
            if int(self.workers) < 0:
                errs.append(f"parallel.workers 不能为负: {self.workers!r}")
        except (TypeError, ValueError):
            errs.append(f"parallel.workers 必须是整数: {self.workers!r}")
        if not isinstance(self.exclusive, bool):
            errs.append(f"parallel.exclusive 必须是布尔: {self.exclusive!r}")
        return errs


def _positive(value: Any) -> int:
    """取正整数值；非法 / 非正一律 0（= 该层不设上限）。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def from_dict(data: Any) -> "ParallelPolicy | None":
    """从 dict 解析；无效（含缺 ``mode``）返回 None。"""
    if not isinstance(data, dict):
        return None
    mode = data.get("mode")
    if not isinstance(mode, str) or mode not in MODES:
        return None
    try:
        workers = int(data.get("workers", 4))
    except (TypeError, ValueError):
        return None
    if workers < 0:
        return None
    exclusive = data.get("exclusive", False)
    if not isinstance(exclusive, bool):
        return None
    return ParallelPolicy(mode=mode, workers=workers, exclusive=exclusive)


def resolve(manifest_default: ParallelPolicy,
            override: Any) -> ParallelPolicy:
    """manifest 默认 + 步骤覆盖 → 最终策略。

    - ``override`` 是 None / 非法 dict → 用 manifest 默认；
    - ``override`` 是合法 dict → 完全替换 manifest 默认。
    """
    d = from_dict(override)
    return d if d is not None else manifest_default


def pmap(items: Sequence[_T], fn: Callable[[_T], _R], workers: int = 0, *,
         name: str = "pmap") -> list[_R | BaseException]:
    """保序执行 ``fn``：返回与 ``items`` 等长的「结果或异常」。

    - ``workers`` 不大于 1 或只有一项时退化为串行（不起线程）；
    - 异常按**位置**存进结果表，由调用方决定语义（逐源更新记失败、组内分支
      整体失败），本函数既不抛也不早停——清理要等所有分支退出：Windows 上
      删被占用的目录会失败；
    - 线程一律经 :func:`src.core.log_scope.spawn` 起，日志作用域随调用方。
    """
    total = len(items)
    if total == 0:
        return []
    out: list[Any] = [None] * total

    cap = _positive(workers)
    if cap:
        cap = min(cap, total)
    if cap <= 1:
        for i, item in enumerate(items):
            try:
                out[i] = fn(item)
            except Exception as e:              # noqa: BLE001 —— 分类归调用方
                out[i] = e
        return out

    pending: "queue.Queue[int]" = queue.Queue()
    for i in range(total):
        pending.put(i)

    def worker() -> None:
        while True:
            try:
                i = pending.get_nowait()
            except queue.Empty:
                return
            try:
                out[i] = fn(items[i])
            except BaseException as e:          # noqa: BLE001 —— 线程内无处抛
                out[i] = e

    threads = [spawn(worker, name=f"{name}-{i}") for i in range(cap)]
    # 轮询 join 而不是一次性 join：主线程仍能及时收到 Ctrl-C。
    for t in threads:
        while t.is_alive():
            t.join(timeout=0.2)
    return out


__all__ = ["MODES", "ParallelPolicy", "from_dict", "resolve", "pmap"]
