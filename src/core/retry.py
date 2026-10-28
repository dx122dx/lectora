# -*- coding: utf-8 -*-
"""重试策略与执行器：manifest 默认 + source.method.params.retry 覆盖。

``RetryPolicy`` 只描述策略；:func:`retry_call` 是唯一执行器，保证各来源的
重试语义（尤其 Ctrl-C 不被吞）一致。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, TypeVar

#: 沙箱可见：只有策略对象；``retry_call`` / ``resolve`` 会 sleep 并读全局配置，
#: 插件用不上。
__safe__ = ["RetryPolicy"]


@dataclass
class RetryPolicy:
    """重试策略。

    - ``max_times``：总尝试次数（含首次）。1 表示不重试。
    - ``delay``：每次重试前的等待秒数。
    """

    max_times: int = 3
    delay: float = 2.0

    def max_attempts(self) -> int:
        return max(1, int(self.max_times))

    def delay_for(self, retry_index: int) -> float:
        """第 ``retry_index`` 次重试（从 1 开始）的等待秒数。"""
        return max(0.0, float(self.delay))


def from_dict(data: Any) -> Optional[RetryPolicy]:
    """从 dict 解析；无效返回 None。"""
    if not isinstance(data, dict):
        return None
    try:
        return RetryPolicy(
            max_times=int(data.get("max_times", 3)),
            delay=float(data.get("delay", 2.0)),
        )
    except (TypeError, ValueError):
        return None


def resolve(manifest_default: RetryPolicy,
            override: Any) -> RetryPolicy:
    """manifest 默认 + source 覆盖 → 最终策略。

    - ``override`` 是 None / 非法 dict → 用 manifest 默认；
    - ``override`` 是合法 dict → 完全替换 manifest 默认。
    """
    d = from_dict(override)
    return d if d is not None else manifest_default


_T = TypeVar("_T")


def retry_call(policy: RetryPolicy, fn: Callable[[], _T], *,
               retry_on: tuple[type[BaseException], ...] = (Exception,),
               on_error: Optional[Callable[[BaseException], None]] = None,
               on_retry: Optional[Callable[[int, BaseException, float], None]] = None
               ) -> _T:
    """按 ``policy`` 执行 ``fn``：失败重试；最后一次仍失败则抛原异常。

    - 只重试 ``retry_on`` 里的类型；其余异常（含 ``KeyboardInterrupt``）立即
      抛出，因此 Ctrl-C 永远不会被吞；
    - ``on_error``：**每次**失败后调用（含不重试的那次），用于清理半成品；
    - ``on_retry``：确定要重试时调用 ``(attempt, exc, delay)``，用于日志；
      等待由本函数 ``time.sleep`` 完成。
    """
    attempts = policy.max_attempts()
    last: Optional[BaseException] = None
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