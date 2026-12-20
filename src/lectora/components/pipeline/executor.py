# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""pipeline 执行器：重试与并行分派。

策略在 :mod:`lectora.components.module.policy`，执行器只此一份：各调用点的重试 / 并行语义
必须一致（保序、不早停、不吞 Ctrl-C）。

- :func:`retry_call`：所有来源的重试走它；
- :func:`pmap`：所有组内并发走它，线程一律经
  :func:`lectora.utils.log_scope.spawn` 起，日志作用域随调用方。
"""
from __future__ import annotations

import queue
import time
from typing import Any, Callable, Sequence, TypeVar

from lectora.utils.log_scope import spawn
from lectora.components.module.policy import RetryPolicy

_T = TypeVar("_T")
_R = TypeVar("_R")


def retry_call(policy: RetryPolicy, fn: Callable[[], _T], *,
               retry_on: tuple[type[BaseException], ...] = (Exception,),
               on_error: Callable[[BaseException], None] | None = None,
               on_retry: Callable[[int, BaseException, float], None] | None = None
               ) -> _T:
    """按 ``policy`` 执行 ``fn``：失败重试；最后一次仍失败则抛原异常。

    - 只重试 ``retry_on`` 里的类型；其余异常（含 ``KeyboardInterrupt``）立即
      抛出，因此 Ctrl-C 永远不会被吞；
    - ``on_error``：**每次**失败后调用（含不重试的那次），用于清理半成品；
    - ``on_retry``：确定要重试时调用 ``(attempt, exc, delay)``，用于日志；
      等待由本函数 ``time.sleep`` 完成。
    """
    attempts = policy.max_attempts()
    last: BaseException | None = None
    for i in range(1, attempts + 1):
        try:
            return fn()
        except BaseException as e:            # noqa: BLE001（分类由 retry_on 决定）
            if on_error is not None:
                on_error(e)
            if not isinstance(e, retry_on):
                raise
            last = e
            if i < attempts:
                wait = policy.delay_for(i)
                if on_retry is not None:
                    on_retry(i, e, wait)
                time.sleep(wait)
    raise last if last is not None else RuntimeError("重试失败")


def _positive(value: Any) -> int:
    """取正整数值；非法 / 非正一律 0（= 不设上限）。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def pmap(items: Sequence[_T], fn: Callable[[_T], _R], workers: int = 0, *,
         name: str = "pmap") -> list[_R | BaseException]:
    """保序执行 ``fn``：返回与 ``items`` 等长的「结果或异常」。

    - ``workers`` 不大于 1 或只有一项时退化为串行（不起线程）；
    - 异常按**位置**存进结果表，由调用方决定语义（逐源更新记失败、组内分支
      整体失败），本函数既不抛也不早停——清理要等所有分支退出：Windows 上
      删被占用的目录会失败。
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


__all__ = ["pmap", "retry_call"]
