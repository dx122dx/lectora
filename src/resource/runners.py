# -*- coding: utf-8 -*-
"""内置 Runner：get / library / read / open / json / url-bases。

约定：
    - runner 只解释 ``(content, params)``，返回 ``Response``；
    - **不接触** origin-type 与 path 语义（那是 origin 的事）；
    - 只判断"收到的内容是否合法"（isinstance），不猜它从哪来；
    - 不做递归、下载、深度限制（那是调用方的职责）。

内容 → 产出：

    Path      → open 的 IO 对象（先归一绝对路径，``f.name`` 可用）
    Chapter   → dict（content）／按 query 的视图（library）
    JsonFile  → json
    str       → url（get 返回原始值，不二次 resolve）
    list      → urls（url-bases）
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.app_context import AppContext
from ..json_file import JsonFile
from .types import (ERROR_CODE_INTERNAL, ERROR_CODE_MALFORMED,
                    ERROR_CODE_NOT_FOUND, ERROR_CODE_UNSUPPORTED,
                    ORIGIN_RUNNER, Url)
from .uri import Response

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from ..security import TokenLike

__all__ = [
    "GetRunner", "LibraryRunner", "ReadRunner", "OpenRunner",
    "JsonRunner", "UrlBasesRunner", "register_builtin_runners",
]


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

def _open_abs(path: Path, *args: Any, **kwargs: Any):
    """归一成绝对路径后再 open：调用方可用 ``f.name`` 拿到路径。"""
    return open(str(Path(path).resolve()), *args, **kwargs)


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(str(value).strip() or default)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


_TRUE_VALUES = ("1", "true", "yes", "on")


def _truthy(value: Any) -> bool:
    """宽松真值解析（``1/true/yes/on``，大小写不敏感）—— query 参数用。"""
    return str(value or "").strip().lower() in _TRUE_VALUES


# --------------------------------------------------------------------------- #
# get
# --------------------------------------------------------------------------- #

class GetRunner:
    """按**内容类型**分派：文件 → IO；其余按类型原样返回。"""

    def run(self, content: Any, params: dict,
            token: "TokenLike | None" = None) -> Response:
        if isinstance(content, Path):
            return self._file(content)
        if isinstance(content, dict):           # Chapter
            return Response(kind="content", data=content)
        if isinstance(content, JsonFile):
            return Response(kind="json", data=content)
        if isinstance(content, Url):            # external / 新建任务的 URI
            return Response(kind="url", data=str(content))
        if isinstance(content, str):            # 恰好是字符串的字段值
            return Response(kind="value", data=content)
        if content is None:
            return Response.fail(ERROR_CODE_NOT_FOUND, "内容为空",
                                 origin=ORIGIN_RUNNER)
        return Response(kind="value", data=content)

    @staticmethod
    def _file(path: Path) -> Response:
        if not path.is_file():
            return Response.fail(ERROR_CODE_NOT_FOUND,
                                 f"文件不存在：{path.name}",
                                 origin=ORIGIN_RUNNER)
        try:
            return Response(kind="open", data=_open_abs(path, "rb"))
        except OSError as e:
            return Response.fail(ERROR_CODE_INTERNAL, f"打开失败：{e}",
                                 origin=ORIGIN_RUNNER)


# --------------------------------------------------------------------------- #
# library（content 的只读视图）
# --------------------------------------------------------------------------- #

class LibraryRunner:
    """``library://content/<rel>?query=...``：只接受 Chapter，只读。"""

    _QUERIES = ("children", "search", "count")
    _LIMIT_MAX = 1000
    _Q_MAX = 200

    def run(self, content: Any, params: dict,
            token: "TokenLike | None" = None) -> Response:
        if not isinstance(content, dict):
            return Response.fail(
                ERROR_CODE_MALFORMED,
                f"library 只接受 Chapter：{type(content).__name__}",
                origin=ORIGIN_RUNNER)
        try:
            lib = AppContext.current().lib
        except Exception as e:  # noqa: BLE001（环境缺失 → internal）
            return Response.fail(ERROR_CODE_INTERNAL,
                                 f"library 需要 AppContext：{e}",
                                 origin=ORIGIN_RUNNER)

        q = str(params.get("query") or "").strip()
        if q not in self._QUERIES:
            return Response.fail(ERROR_CODE_UNSUPPORTED,
                                 f"不支持的 query：{q or '(空)'}",
                                 origin=ORIGIN_RUNNER)

        rel = str(content.get("path") or "")
        # ``iter=1``：返回**惰性**流（``ChildrenStream`` / ``SearchStream``，
        # 由 handler 逐行写出）；此时 ``limit=0`` 表示全量。
        lazy = _truthy(params.get("iter"))
        offset = _int(params.get("offset"), 0, 0, 10 ** 7)
        limit = _int(params.get("limit"), 0 if lazy else 250,
                     0 if lazy else 1, self._LIMIT_MAX)

        if q == "children":
            if lazy:
                return Response(kind="stream",
                                data=lib.iter_children(rel, offset, limit))
            return Response(kind="value",
                            data=lib.children(rel, offset, limit))
        if q == "search":
            kw = str(params.get("q") or "")[:self._Q_MAX]
            if lazy:
                return Response(kind="stream",
                                data=lib.iter_search(kw, offset, limit))
            return Response(kind="value",
                            data=lib.search(kw, offset, limit))
        # ``rel=""`` = 根目录：同样走递归统计（"共 N 篇"要能统计整个库）
        return Response(kind="value", data={"counts": lib.count_paths([rel])})


# --------------------------------------------------------------------------- #
# read（强制 mode=r 的 open）
# --------------------------------------------------------------------------- #

class ReadRunner:

    def run(self, content: Any, params: dict,
            token: "TokenLike | None" = None) -> Response:
        if not isinstance(content, Path):
            return Response.fail(ERROR_CODE_MALFORMED, "read 只接受文件",
                                 origin=ORIGIN_RUNNER)
        enc = params.get("encoding") or "utf-8"
        try:
            f = _open_abs(content, "r", encoding=enc)
        except (OSError, ValueError) as e:
            return Response.fail(ERROR_CODE_INTERNAL, f"打开失败：{e}",
                                 origin=ORIGIN_RUNNER)
        return Response(kind="open", data=f)


# --------------------------------------------------------------------------- #
# open（支持 mode / encoding / buffering / newline）
# --------------------------------------------------------------------------- #

class OpenRunner:

    _ALLOWED = ("mode", "encoding", "buffering", "newline")

    def run(self, content: Any, params: dict,
            token: "TokenLike | None" = None) -> Response:
        if not isinstance(content, Path):
            return Response.fail(ERROR_CODE_MALFORMED, "open 只接受文件",
                                 origin=ORIGIN_RUNNER)
        try:
            content.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return Response.fail(ERROR_CODE_INTERNAL, f"创建父目录失败：{e}",
                                 origin=ORIGIN_RUNNER)

        kwargs: dict = {}
        for k in self._ALLOWED:
            if k not in params or params[k] == "":
                continue
            if k == "buffering":
                try:
                    kwargs[k] = int(params[k])
                except (TypeError, ValueError):
                    continue
            else:
                kwargs[k] = params[k]
        try:
            f = _open_abs(content, **kwargs)
        except (OSError, ValueError) as e:
            return Response.fail(ERROR_CODE_INTERNAL, f"打开失败：{e}",
                                 origin=ORIGIN_RUNNER)
        return Response(kind="open", data=f)


# --------------------------------------------------------------------------- #
# json（返回 JsonFile）
# --------------------------------------------------------------------------- #

class JsonRunner:

    def run(self, content: Any, params: dict,
            token: "TokenLike | None" = None) -> Response:
        if not isinstance(content, Path):
            return Response.fail(ERROR_CODE_MALFORMED, "json 只接受文件",
                                 origin=ORIGIN_RUNNER)
        return Response(kind="json", data=JsonFile.from_file(content))


# --------------------------------------------------------------------------- #
# url-bases（base 列表 → 拼候选 URL）
# --------------------------------------------------------------------------- #

class UrlBasesRunner:

    def run(self, content: Any, params: dict,
            token: "TokenLike | None" = None) -> Response:
        if not isinstance(content, list):
            return Response.fail(
                ERROR_CODE_MALFORMED,
                f"url-bases 只接受列表：{type(content).__name__}",
                origin=ORIGIN_RUNNER)
        rel = str(params.get("path", "") or "").lstrip("/")
        urls = [str(b).rstrip("/") + "/" + rel for b in content]
        return Response(kind="urls", data=urls)


# --------------------------------------------------------------------------- #
# 注册
# --------------------------------------------------------------------------- #

def register_builtin_runners(reg) -> None:
    """注册 runner × origin 矩阵。非法组合在注册期就不存在。"""
    get_r = GetRunner()
    reg.register("get",       "assets",   get_r)
    reg.register("get",       "content",  get_r)
    reg.register("get",       "external", get_r)
    reg.register("get",       "config",   get_r)
    reg.register("get",       "fonts",    get_r)
    reg.register("get",       "modules",  get_r)
    reg.register("get",       "task",     get_r)
    reg.register("get",       "security", get_r)
    reg.register("library",   "content",  LibraryRunner())
    reg.register("read",      "assets",   ReadRunner())
    reg.register("open",      "assets",   OpenRunner())
    reg.register("json",      "assets",   JsonRunner())
    reg.register("url-bases", "assets",   UrlBasesRunner())
