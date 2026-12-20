# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""日志作用域标签：把「这条日志属于谁、属于哪一层」写进**消息文本**。

同一时刻有多个执行域在跑（多源并行更新、源里的延迟抓取、导出……），仅凭
``[builtins.fetch]`` 这类 logger 名无法分辨日志出自谁。本模块用 contextvar
记录**调用链上的作用域栈**，再由挂在 handler 上的 filter 把 ``[a/b/c]``
前置到消息 —— 路径式，段从外到内各代表一层：

    with tag_scope("export"):        # 外层
        with tag_scope("ns:name"):    # 内层
            _log.info("开始更新")     # → INFO  [export/ns:name] 开始更新

为什么不进 formatter：``utils.console`` 是纯输出层，不该知道「源」「导出」这类
业务概念；各模块用模块级 logger 打日志，也不该为了加标签改成带前缀的 logger。
filter 只改消息文本，level / logger 名 / exc_info 一律不动。

跨线程：contextvar 不会自动传播到新线程，本模块提供 :func:`spawn`（内部
``copy_context().run``）起线程并**继承当前栈**；标签不跨线程隐式泄漏
（不 patch ``threading``，也不给别的线程留下后门）。
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import threading
from typing import Any, Callable, Generator

# 作用域栈：外层在前。默认空栈（= 无标签）。
_TAGS: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "reader_log_tags", default=())

# 同一条 record 可能经过多个 handler，只前置一次。
_MARK = "_reader_tag_applied"


# --------------------------------------------------------------------------- #
# 作用域
# --------------------------------------------------------------------------- #

def current_tags() -> tuple[str, ...]:
    """当前作用域栈（外 → 内）。"""
    return _TAGS.get()


def current_tag() -> str:
    """当前作用域的路径形式（``a/b/c``；无作用域 → 空串）。"""
    return "/".join(_TAGS.get())


@contextlib.contextmanager
def tag_scope(tag: str) -> Generator[None, None, None]:
    """进入一层作用域；空标签表示「不加层」，沿用外层。

    退出（含异常）自动还原进入前的栈；相邻同名不重复压入，避免把
    自己套自己写成 ``a/a/a``。
    """
    value = str(tag or "").strip()
    if not value:
        yield
        return
    prev = _TAGS.get()
    stack = prev if prev and prev[-1] == value else prev + (value,)
    token = _TAGS.set(stack)
    try:
        install()
        yield
    finally:
        _TAGS.reset(token)


def spawn(target: Callable[..., Any], *args: Any,
          name: str | None = None, daemon: bool = True,
          **kwargs: Any) -> threading.Thread:
    """起线程并继承调用方的作用域栈（**已启动**）。

    用它代替裸 ``threading.Thread(...)``：新线程里的日志会带上与调用方
    相同的 ``a/b/c`` 前缀，退出时各自还原，互不影响。
    """
    ctx = contextvars.copy_context()

    def _run(*a: Any, **kw: Any) -> Any:
        return ctx.run(target, *a, **kw)

    t = threading.Thread(target=_run, args=args, kwargs=kwargs,
                         name=name, daemon=daemon)
    t.start()
    return t


# --------------------------------------------------------------------------- #
# filter
# --------------------------------------------------------------------------- #

class _TagFilter(logging.Filter):
    """给当前作用域内的记录前置 ``[a/b/c]``。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, _MARK, False):
            return True
        tag = current_tag()
        if not tag:
            return True
        # 只前置 msg 格式串：args 留着，getMessage() 仍会做 % 格式化。
        record.msg = f"[{tag}] {record.msg}"
        setattr(record, _MARK, True)
        return True


_filter = _TagFilter()
_INSTALLED = "_reader_tag_filter"


def install(logger_name: str = "reader") -> None:
    """给该 logger 现有 / 后续的 handler 装上标签 filter（幂等）。

    ``setup_logging`` 是幂等的（重复调用复用已注册 handler），因此这里用
    「对象自带标记」而非进程级集合记账，handler 被移除后重新挂载也能补装。
    """
    for h in logging.getLogger(logger_name).handlers:
        if getattr(h, _INSTALLED, False):
            continue
        h.addFilter(_filter)
        setattr(h, _INSTALLED, True)


__all__ = ["tag_scope", "spawn", "current_tag", "current_tags", "install"]
