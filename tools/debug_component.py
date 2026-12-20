# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""调试组件：把常用调试动作挂成 ``DebugComponent``。

作为 ``agent.py`` 的 agent 挂载::

    python agent.py --agent:tools/debug_component.py browse

通过 ``session.get[shared.DebugComponent]()`` 获取视图（``shared`` 是调试共享私有子空间
``agentsShared._debugging_shared_namespace``）；命令后的参数不再用于字段别名。

视图里的方法都走真实调用链（同样的 URI 语义、同样的鉴权），不复制业务逻辑：
``resolve`` 是原始分派，其余是 facade 的薄包装。持有的 token 是 ``*://**``，
只适合受信本机。
"""
from __future__ import annotations

import pydoc
import sys
import sys as _sys
import time
from pathlib import Path as _Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Optional

_SRC = _Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in _sys.path:
    _sys.path.insert(0, str(_SRC))

from lectora.components.security.component import acquire_token
from lectora.components.security import TokenLike, TokenStr
from lectora.core import session  # noqa: E402
from lectora.core.session import Component  # noqa: E402
from lectora.facade import Facade

if TYPE_CHECKING:
    from lectora.components.content.library import (ChildrenView, NavResult,
                                                    SearchResult)
    from lectora.components.resource.types import Chapter
    from lectora.components.resource.uri import Response
    from lectora.components.task.manager import TaskSnapshot
    from lectora.core.session import Session

#: 调试视图持有的权限：能摸到任何 URI。调试专用，不要用在非受信环境。
DEBUG_PERMISSIONS = ("*://**",)

class HelpText(str):
    """``help()`` 的返回值：顶层回显直接给出文本，不必再套 ``print``。

    ``pydoc`` 用「字母``\\b``字母」做加粗，直接回显会满屏 ``\\x08``；``repr``
    给回纯文本，REPL 里敲 ``dbg.help(obj)`` 就已经是排好版的样子。
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return str(self)


class DebugView:
    """``session.get[shared.DebugComponent]()`` 的产出：常用调试动作的薄包装。"""

    __slots__ = ("session", "token")

    def __init__(self, sess: "session.Session",
                 token: TokenLike | None = None) -> None:
        self.session: "session.Session" = sess
        self.token: TokenLike | None = token

    # ---- 原始分派 ---- #

    def resolve(self, uri: str, **params: Any) -> "Response":
        """按 URI 走完整链路：解析 → 鉴权 → origin 产出 → runner 分派。"""
        from lectora.components.resource.component import UriRegistryComponent

        return self.session.get[UriRegistryComponent]().resolve(
            uri, token=self.token, **params)

    # ---- 内容 ---- #

    def read(self, rel: str = "", *, raw: bool = False) -> "Chapter":
        """读节点（章节或目录）。``raw=True`` 不渲染、不展开占位符。"""
        return self._facade().content.read(rel, raw=raw)

    def children(self, rel: str = "", *, offset: int = 0,
                 limit: int = 50) -> "ChildrenView":
        """直接子条目（分页视图）。"""
        return self._facade().content.children(rel, offset=offset, limit=limit)

    def count(self, rel: str = "") -> int:
        """``rel`` 下的章节数（``""`` = 整库）。"""
        return self._facade().content.count(rel)

    def nav(self, rel: str) -> "NavResult":
        """同目录内上一章 / 下一章。"""
        return self._facade().content.nav(rel)

    def search(self, q: str, *, limit: int = 20) -> "SearchResult":
        """按标题 / 标签搜索。"""
        return self._facade().content.search(q, limit=limit)

    # ---- 任务 ---- #

    def task(self, kind: str, key: str) -> Optional["TaskSnapshot"]:
        """单个任务快照；不存在 → ``None``。"""
        from lectora.components.task.component import TaskComponent

        tasks = self.session.get[TaskComponent]()
        found = tasks.get(kind, key)
        return tasks.snapshot(found) if found is not None else None

    def tasks(self, *, kind: str = "",
              state: str = "") -> list["TaskSnapshot"]:
        """任务快照列表（``kind`` / ``state`` 过滤）。"""
        from lectora.components.task.component import TaskComponent

        return self.session.get[TaskComponent]().list(kind=kind, state=state)

    # ---- 缓存 ---- #

    def clear_cache(self, rel: str = "", *, index: bool = False) -> dict[str, int]:
        """清运行期缓存，返回各缓存被清掉的条数。

        ``rel`` 为空 = 全清；``index=True`` 连标题索引一起丢（下次搜索重建，
        全库扫描，慢）。缓存是 Library / VFS 的私有状态，调试工具直接读它们的
        字段比在 lectora 上开一个「清缓存」API 更合适——后者只为调试而存在。
        """
        from lectora.components.content.component import LibraryComponent

        lib = self.session.get[LibraryComponent]()
        rel = rel.strip("/")
        chapter_cache = lib._chapter_cache                    # noqa: SLF001
        cleared = len(chapter_cache) if not rel else int(rel in chapter_cache)
        if rel:
            chapter_cache.pop(rel, None)
        else:
            chapter_cache.clear()
        lib.vfs.invalidate(rel)
        dropped_index = 0
        if index and lib._title_index is not None:            # noqa: SLF001
            dropped_index = len(lib._title_index)             # noqa: SLF001
            lib._title_index = None                           # noqa: SLF001
        return {"chapter": cleared, "index": dropped_index}

    # ---- 帮助 ---- #

    def help(self, obj: Any = None) -> str:
        """``pydoc`` 风格的帮助文本；``obj=None`` 时看本视图自己。

        传对象就用它（类、实例、函数都行），等价于 ``help(obj)`` 的内容，
        只是**返回**而不是打印：顶层回显即排版好的文本，要写别处再 ``print``。
        """
        if obj is None:
            text = pydoc.render_doc(type(self), title="调试视图 %s")
        else:
            text = pydoc.render_doc(obj)
        return HelpText(text)

    # ---- 内部 ---- #

    def _facade(self) -> Facade:
        return Facade(self.token)

    def __repr__(self) -> str:
        token = TokenStr.of(self.token)
        return f"<DebugView token={token!r}>"


@session.marks.component("debug")
@acquire_token(DEBUG_PERMISSIONS)
class DebugComponent(Component[DebugView]):
    """调试视图的 Session 组件；在 Session 就绪后注册。"""

    def __init__(self, session: "session.Session", params: dict,
                 *, token: TokenLike | None = None) -> None:
        self.session: "session.Session" = session
        self.value: DebugView = DebugView(session, token)


def premain(args: str) -> None:
    """校验启动；实际注册在 ``agentmain`` 等待 Session 就绪后进行。"""
    if (args or "").strip():
        print("[debug_component] 参数已忽略：通过 "
              "session.get[shared.DebugComponent]() 获取调试视图", file=sys.stderr)


def _wait_session(timeout: float = 10.0) -> Optional["Session"]:
    """等主程序装好 Session；超时返回 ``None``，不在后台无限挂着。"""
    from lectora.core.session import Session

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        sess = Session.maybe_current()
        if sess is not None:
            return sess
        time.sleep(0.05)
    return None


def _debugging_shared() -> Optional[SimpleNamespace]:
    """取调试共享私有子空间（首次创建）；未经 ``agent.py`` 加载时无共享对象。"""
    shared = globals().get("agentsShared")
    if shared is None:
        return None
    subs = shared.__dict__.setdefault(
        "_debugging_shared_namespace", SimpleNamespace())
    return subs


def agentmain(args: str) -> None:
    """等待主程序建好 Session 后显式注册 DebugComponent，并挂进调试共享空间。"""
    sess = _wait_session()
    if sess is None:
        print("[debug_component] 等待 Session 超时（主程序可能已退出），未注册",
              file=sys.stderr)
        return
    added = sess.register[DebugComponent]()
    subs = _debugging_shared()
    if subs is not None:
        setattr(subs, "DebugComponent", DebugComponent)
    state = "已注册" if added else "已在当前 Session 注册，跳过"
    print(f"[debug_component] {state} DebugComponent（DebugView，"
          f"权限 {' '.join(DEBUG_PERMISSIONS)}）；"
          "通过 session.get[shared.DebugComponent]() 获取", file=sys.stderr)


__all__ = ["DEBUG_PERMISSIONS", "HelpText", "DebugView", "DebugComponent",
           "premain", "agentmain"]
