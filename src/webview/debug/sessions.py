# -*- coding: utf-8 -*-
"""调试会话表：服务端签发 sessionId，绑定创建者的浏览器 token 摘要。

绑定粒度用 token 摘要（``TokenDigest``）而不是 token 文本：``/api/auth/renew``
只延长 ``expires_at``、不更换 token 字符串，所以摘要跨续期稳定；换成另一个
token 携带同一 sessionId 时摘要必然不同，直接拒绝。

会话只活在进程内存里：进程退出即清空，不写盘，也不跨进程共享。
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Optional

from . import log

if TYPE_CHECKING:  # 避免 sessions <-> context 的导入环
    from .context import DebugContext

# token_urlsafe(18) → 24 个字符，足够随机且便于肉眼区分。
_ID_BYTES = 18


class SessionNotFound(KeyError):
    """sessionId 不存在、已回收，或不属于当前 token。"""


@dataclass
class DebugSession:
    """一个 REPL 会话：命名空间 + 多个可切换的调试上下文。"""

    id: str
    owner: str                     # TokenDigest（hex 文本）
    created: float
    last_used: float
    globals: dict[str, Any] = field(default_factory=dict)
    contexts: dict[str, "DebugContext"] = field(default_factory=dict)
    current: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)

    def context(self, name: Optional[str] = None) -> "DebugContext":
        key = name or self.current
        try:
            return self.contexts[key]
        except KeyError:
            raise SessionNotFound(f"上下文不存在：{key}") from None


class SessionStore:
    """进程内会话表。

    ``get`` / ``create`` / ``drop`` 都在同一把锁内改表；执行代码时另持会话
    自己的 ``lock``（同一会话串行，不同会话并行）。
    """

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._items: dict[str, DebugSession] = {}

    # ------------------------------------------------------------------ #
    # 查询 / 创建
    # ------------------------------------------------------------------ #

    def get(self, session_id: str, owner: str) -> DebugSession:
        with self._lock:
            session = self._items.get(session_id)
            if session is None or session.owner != owner:
                # 不区分"不存在"与"不属于你"：不泄露 sessionId 是否被占用。
                raise SessionNotFound(session_id)
            session.last_used = time.time()
            return session

    def create(self, owner: str, *, ttl: int, max_sessions: int) -> DebugSession:
        now = time.time()
        with self._lock:
            self._sweep_locked(now, ttl)
            self._evict_locked(max_sessions)
            session_id = self._new_id_locked()
            session = DebugSession(
                id=session_id, owner=owner, created=now, last_used=now)
            self._items[session_id] = session
        log.info("[debug-console] 会话已创建 %s", _short(session_id))
        return session

    def drop(self, session_id: str) -> None:
        with self._lock:
            self._items.pop(session_id, None)
        log.info("[debug-console] 会话已关闭 %s", _short(session_id))

    # ------------------------------------------------------------------ #
    # 回收
    # ------------------------------------------------------------------ #

    def sweep(self, ttl: int) -> None:
        if ttl <= 0:
            return
        with self._lock:
            self._sweep_locked(time.time(), ttl)

    def _sweep_locked(self, now: float, ttl: int) -> None:
        if ttl <= 0:
            return
        expired = [sid for sid, s in self._items.items()
                   if now - s.last_used > ttl]
        for sid in expired:
            self._items.pop(sid, None)
            log.info("[debug-console] 会话空闲回收 %s", _short(sid))

    def _evict_locked(self, max_sessions: int) -> None:
        while len(self._items) >= max_sessions:
            victims = sorted(self._items.values(), key=lambda s: s.last_used)
            for victim in victims:
                # 正在执行的会话不淘汰：执行完它自然变成最久未用。
                if victim.lock.acquire(blocking=False):
                    try:
                        self._items.pop(victim.id, None)
                        log.info("[debug-console] 会话超限淘汰 %s",
                                 _short(victim.id))
                        break
                    finally:
                        victim.lock.release()
            else:
                return

    def _new_id_locked(self) -> str:
        while True:
            sid = secrets.token_urlsafe(_ID_BYTES)
            if sid not in self._items:
                return sid


def _short(session_id: str) -> str:
    """日志里只露前 8 位：防止 sessionId 盗用。"""
    return session_id[:8]


# 进程级单例：与 ExportServer 同生命期。
STORE = SessionStore()
