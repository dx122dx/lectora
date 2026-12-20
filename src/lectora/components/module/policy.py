# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""模块执行策略：重试与并行分派。

策略只描述「应该怎么执行」，执行器在 :mod:`lectora.components.pipeline.executor`。策略归
module：它们是 ``ModuleManifest`` 的字段类型，外部模块声明 manifest 时直接
用本模块的类型，不依赖 pipeline。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional, TypeAlias

_ParallelPolicyMode: TypeAlias = Literal["raw", "serial", "parallel"]

#: 复合 Bundle 的分派方式：``raw`` 整组交给模块，其余两种逐元素各调一次。
MODES = ("raw", "serial", "parallel")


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


# --------------------------------------------------------------------------- #
# 解析：manifest 默认 + source / 步骤覆盖
# --------------------------------------------------------------------------- #

def retry_from_dict(data: Any) -> Optional[RetryPolicy]:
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


def retry_resolve(manifest_default: RetryPolicy, override: Any) -> RetryPolicy:
    """manifest 默认 + source 覆盖 → 最终策略。

    - ``override`` 是 None / 非法 dict → 用 manifest 默认；
    - ``override`` 是合法 dict → 完全替换 manifest 默认。
    """
    d = retry_from_dict(override)
    return d if d is not None else manifest_default


def parallel_from_dict(data: Any) -> Optional[ParallelPolicy]:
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


def parallel_resolve(manifest_default: ParallelPolicy,
                     override: Any) -> ParallelPolicy:
    """manifest 默认 + 步骤覆盖 → 最终策略。

    - ``override`` 是 None / 非法 dict → 用 manifest 默认；
    - ``override`` 是合法 dict → 完全替换 manifest 默认。
    """
    d = parallel_from_dict(override)
    return d if d is not None else manifest_default


__all__ = [
    "MODES",
    "ParallelPolicy", "RetryPolicy",
    "parallel_from_dict", "parallel_resolve",
    "retry_from_dict", "retry_resolve",
]
