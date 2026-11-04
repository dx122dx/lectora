# -*- coding: utf-8 -*-
"""调试组件：把常用调试动作挂成 ``session.<字段名>``。

作为 ``agent.py`` 的 agent 挂载::

    python agent.py --agent:tools/debug_component.py=d1,d2 browse

参数是逗号分隔的字段名（省略 = ``debug``）。一个名字一个视图，多个可以并存，
互不覆盖；与其他组件重名时跳过并告警（不抢别人的资源）。

视图里的方法都走真实调用链（同样的 URI 语义、同样的鉴权），不复制业务逻辑：
``resolve`` 是原始分派，其余是 facade 的薄包装。持有的 token 是 ``*://**``，
只适合受信本机。
"""
from __future__ import annotations

import pydoc
import sys
import sys as _sys
from pathlib import Path as _Path
from typing import TYPE_CHECKING, Any, Optional

_SRC = _Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in _sys.path:
    _sys.path.insert(0, str(_SRC))

from lectora.components.security import TokenLike, TokenStr, acquire_token
from lectora.core import session  # noqa: E402
from lectora.facade import Facade

if TYPE_CHECKING:
    from lectora.components.content.library import (ChildrenView, NavResult,
                                                    SearchResult)
    from lectora.components.resource.types import Chapter
    from lectora.components.resource.uri import Response
    from lectora.components.task.manager import TaskSnapshot

#: 调试视图持有的权限：能摸到任何 URI。调试专用，不要用在非受信环境。
DEBUG_PERMISSIONS = ("*://**",)

#: 本 agent 注册过的字段名（用于区分「自己重复注册」与「被别人占用」）。
_FIELDS: set[str] = set()


class HelpText(str):
    """``help()`` 的返回值：顶层回显直接给出文本，不必再套 ``print``。

    ``pydoc`` 用「字母``\\b``字母」做加粗，直接回显会满屏 ``\\x08``；``repr``
    给回纯文本，REPL 里敲 ``dbg.help(obj)`` 就已经是排好版的样子。
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return str(self)


class DebugView:
    """``session.<字段名>`` 的值：常用调试动作的薄包装。"""

    __slots__ = ("session", "token")

    def __init__(self, sess: "session.Session",
                 token: TokenLike | None = None) -> None:
        self.session: "session.Session" = sess
        self.token: TokenLike | None = token

    # ---- 原始分派 ---- #

    def resolve(self, uri: str, **params: Any) -> "Response":
        """按 URI 走完整链路：解析 → 鉴权 → origin 产出 → runner 分派。"""
        return self.session.uri_registry.resolve(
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
        tasks = self.session.tasks
        found = tasks.get(kind, key)
        return tasks.snapshot(found) if found is not None else None

    def tasks(self, *, kind: str = "",
              state: str = "") -> list["TaskSnapshot"]:
        """任务快照列表（``kind`` / ``state`` 过滤）。"""
        return self.session.tasks.list(kind=kind, state=state)

    # ---- 缓存 ---- #

    def clear_cache(self, rel: str = "", *, index: bool = False) -> dict[str, int]:
        """清运行期缓存，返回各缓存被清掉的条数。

        ``rel`` 为空 = 全清；``index=True`` 连标题索引一起丢（下次搜索重建，
        全库扫描，慢）。缓存是 Library / VFS 的私有状态，调试工具直接读它们的
        字段比在 lectora 上开一个「清缓存」API 更合适——后者只为调试而存在。
        """
        lib = self.session.library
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


@acquire_token(DEBUG_PERMISSIONS)
class DebugComponent:
    """调试视图的 Session 组件；字段名由 ``premain`` 按参数注册。"""

    def __init__(self, session: "session.Session", params: dict,
                 *, token: TokenLike | None = None) -> None:
        self.session: "session.Session" = session
        self.value: DebugView = DebugView(session, token)


def _field_names(args: str) -> tuple[str, ...]:
    """``"d1,d2"`` → ``("d1", "d2")``；空串 → ``("debug",)``。

    非法标识符直接抛：启动器会跳过本 agent，比注册出一个访问不了的属性好。
    """
    raw = (args or "").strip()
    if not raw:
        return ("debug",)
    names: list[str] = []
    for part in raw.split(","):
        name = part.strip()
        if not name or name in names:
            continue
        if not name.isidentifier():
            raise ValueError(f"字段名不是合法标识符：{name!r}")
        names.append(name)
    return tuple(names) or ("debug",)


def premain(args: str) -> None:
    """按参数注册字段；重复调用幂等，占用他人字段名时跳过。"""
    added: list[str] = []
    for name in _field_names(args):
        if name in session.marks._REGISTRY and name not in _FIELDS:
            print(f"[debug_component] 字段 session.{name} 已被占用，跳过",
                  file=sys.stderr)
            continue
        session.register(session.marks.component(name, "Any")(DebugComponent))
        _FIELDS.add(name)
        added.append(name)
    if not added:
        print("[debug_component] 未注册任何字段", file=sys.stderr)
        return
    print("[debug_component] 已注册 "
          + " / ".join(f"session.{n}" for n in added)
          + f"（DebugView，权限 {' '.join(DEBUG_PERMISSIONS)}）",
          file=sys.stderr)


__all__ = ["DEBUG_PERMISSIONS", "HelpText", "DebugView", "DebugComponent",
           "premain"]
