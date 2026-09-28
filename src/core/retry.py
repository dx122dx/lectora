# -*- coding: utf-8 -*-
"""重试策略：由 plugin manifest 提供默认，source.method.params.retry 覆盖。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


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

    def max_retries(self) -> int:
        return self.max_attempts() - 1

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