# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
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
    Path      → value（delete：删除条目数 + 是否递归）
"""
from __future__ import annotations
from lectora.core.session import Session

import shutil
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

from lectora.components.config.adapters import to_bool
from lectora.utils.paths import is_contained
from lectora.typecheck import FreeDict
from lectora.utils.json_file import JsonFile
from .types import (ERROR_CODE_INTERNAL, ERROR_CODE_MALFORMED,
                    ERROR_CODE_NOT_FOUND, ERROR_CODE_UNSUPPORTED,
                    ORIGIN_RUNNER, Url)
from .uri import Response, UriRegistry

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from lectora.components.security import TokenLike

__all__ = [
    "GetRunner", "LibraryRunner", "ReadRunner", "OpenRunner",
    "JsonRunner", "UrlBasesRunner", "DeleteRunner",
    "register_builtin_runners",
]


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

def _open_abs(path: Path, *args: Any, **kwargs: Any) -> IO[Any]:
    """归一成绝对路径后再 open：调用方可用 ``f.name`` 拿到路径。"""
    return open(str(Path(path).resolve()), *args, **kwargs)


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(str(value).strip() or default)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))





# --------------------------------------------------------------------------- #
# get
# --------------------------------------------------------------------------- #

class GetRunner:
    """按**内容类型**分派：文件 → IO；其余按类型原样返回。"""

    def run(self, content: Any, params: FreeDict,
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
    """``library://content/<rel>?query=...``：只接受 Chapter，只读。

    ``query`` ∈ ``children`` / ``search`` / ``count`` / ``nav``：
    前两个支持 ``iter=1`` 惰性流，``count`` 给章节数，``nav`` 给同目录
    内的上一章 / 下一章。
    """

    _QUERIES = ("children", "search", "count", "nav")
    _LIMIT_MAX = 1000
    _Q_MAX = 200

    def run(self, content: Any, params: FreeDict,
            token: "TokenLike | None" = None) -> Response:
        if not isinstance(content, dict):
            return Response.fail(
                ERROR_CODE_MALFORMED,
                f"library 只接受 Chapter：{type(content).__name__}",
                origin=ORIGIN_RUNNER)
        try:
            from lectora.components.content.component import LibraryComponent
            lib = Session.current().get[LibraryComponent]()
        except Exception as e:  # noqa: BLE001（环境缺失 → internal）
            return Response.fail(ERROR_CODE_INTERNAL,
                                 f"library 需要 Session：{e}",
                                 origin=ORIGIN_RUNNER)

        q = str(params.get("query") or "").strip()
        if q not in self._QUERIES:
            return Response.fail(ERROR_CODE_UNSUPPORTED,
                                 f"不支持的 query：{q or '(空)'}",
                                 origin=ORIGIN_RUNNER)

        rel = str(content.get("path") or "")
        # ``iter=1``：返回**惰性**流（``ChildrenStream`` / ``SearchStream``，
        # 由 handler 逐行写出）；此时 ``limit=0`` 表示全量。
        lazy = to_bool(params.get("iter"))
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
        if q == "nav":
            return Response(kind="value", data=lib.nav(rel))
        # ``rel=""`` = 根目录：同样走递归统计（"共 N 篇"要能统计整个库）
        return Response(kind="value", data={"counts": lib.count_paths([rel])})


# --------------------------------------------------------------------------- #
# read（强制 mode=r 的 open）
# --------------------------------------------------------------------------- #

class ReadRunner:

    def run(self, content: Any, params: FreeDict,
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

    def run(self, content: Any, params: FreeDict,
            token: "TokenLike | None" = None) -> Response:
        if not isinstance(content, Path):
            return Response.fail(ERROR_CODE_MALFORMED, "open 只接受文件",
                                 origin=ORIGIN_RUNNER)
        try:
            content.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return Response.fail(ERROR_CODE_INTERNAL, f"创建父目录失败：{e}",
                                 origin=ORIGIN_RUNNER)

        kwargs: dict[str, object] = {}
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

    def run(self, content: Any, params: FreeDict,
            token: "TokenLike | None" = None) -> Response:
        if not isinstance(content, Path):
            return Response.fail(ERROR_CODE_MALFORMED, "json 只接受文件",
                                 origin=ORIGIN_RUNNER)
        return Response(kind="json", data=JsonFile.from_file(content))


# --------------------------------------------------------------------------- #
# url-bases（base 列表 → 拼候选 URL）
# --------------------------------------------------------------------------- #

class UrlBasesRunner:

    def run(self, content: Any, params: FreeDict,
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
# delete（删除能力：本调用点显式声明权限才可用）
# --------------------------------------------------------------------------- #

def _count_entries(path: Path) -> int:
    """目录下的条目数（文件 + 子目录）；数不出来 → 0（只影响上报，不影响删除）。"""
    try:
        return sum(1 for _ in path.rglob("*"))
    except OSError:
        return 0


class DeleteRunner:
    """``delete://assets/<...>``：删除文件 / 目录（**不可逆**，故双保险）。

    - 只接受 ``Path`` 内容（与 ``read`` / ``open`` 同口径）；
    - 删除前**再**校验一次包含性：origin 已经校验过（``AssetRef.locate``），但
      删除不可逆，值得纵深防御（与 ``task/item/export/<tid>/<f>`` 同理由）；
    - 目录必须显式 ``recursive=1``：默认拒绝对目录动手 —— 手滑写错一层就删掉
      整个 assets 是不可接受的；
    - 目标不存在 → ``not_found``（"本来就没有"算不算失败由调用方判断，缓存清理
      这类场景把 `not_found` 当正常结果即可）；
    - 返回 ``value``：``{"removed": 条目数, "recursive": bool}``；``removed``
      只数目标**内部**的条目，目标自身不计。

    **权限**：``delete://`` 不在任何默认权限集里（``DEFAULT_PERMISSIONS`` /
    ``ROOT_PERMISSIONS`` 都不含它），必须由调用方显式声明 —— 例如脚本在
    ``uri_permissions`` 里写 ``delete://assets/modules/<ns>:**``。
    """

    def run(self, content: Any, params: FreeDict,
            token: "TokenLike | None" = None) -> Response:
        if not isinstance(content, Path):
            return Response.fail(ERROR_CODE_MALFORMED, "delete 只接受文件",
                                 origin=ORIGIN_RUNNER)
        try:
            from lectora.components.paths.component import PathsComponent
            assets = Path(Session.current().get[PathsComponent]().assets_dir)
        except Exception as e:  # noqa: BLE001（环境缺失 → internal）
            return Response.fail(ERROR_CODE_INTERNAL,
                                 f"delete 需要 Session：{e}",
                                 origin=ORIGIN_RUNNER)
        if not is_contained(content, assets):
            return Response.fail(
                ERROR_CODE_MALFORMED,
                f"拒绝删除 assets 之外的路径：{content}",
                origin=ORIGIN_RUNNER)

        if content.is_dir():
            if not to_bool(params.get("recursive")):
                return Response.fail(
                    ERROR_CODE_MALFORMED,
                    f"目标是目录，需要显式 recursive=1：{content.name}",
                    origin=ORIGIN_RUNNER)
            removed = _count_entries(content)
            try:
                shutil.rmtree(content)
            except OSError as e:
                return Response.fail(ERROR_CODE_INTERNAL, f"删除失败：{e}",
                                     origin=ORIGIN_RUNNER)
            return Response(kind="value",
                            data={"removed": removed, "recursive": True})

        if not content.is_file():
            return Response.fail(ERROR_CODE_NOT_FOUND,
                                 f"文件不存在：{content.name}",
                                 origin=ORIGIN_RUNNER)
        try:
            content.unlink()
        except OSError as e:
            return Response.fail(ERROR_CODE_INTERNAL, f"删除失败：{e}",
                                 origin=ORIGIN_RUNNER)
        return Response(kind="value",
                        data={"removed": 1, "recursive": False})


# --------------------------------------------------------------------------- #
# 注册
# --------------------------------------------------------------------------- #

def register_builtin_runners(reg: UriRegistry) -> None:
    """注册 runner × origin 矩阵。非法组合在注册期就不存在。"""
    get_r = GetRunner()
    reg.register("get",       "assets",   get_r)
    reg.register("get",       "content",  get_r)
    reg.register("get",       "external", get_r)
    reg.register("get",       "config",   get_r)
    reg.register("get",       "fonts",    get_r)

    reg.register("get",       "task",     get_r)
    reg.register("get",       "security", get_r)
    reg.register("get",       "contribution", get_r)
    reg.register("library",   "content",  LibraryRunner())
    reg.register("read",      "assets",   ReadRunner())
    reg.register("open",      "assets",   OpenRunner())
    reg.register("json",      "assets",   JsonRunner())
    reg.register("url-bases", "assets",   UrlBasesRunner())
    reg.register("delete",    "assets",   DeleteRunner())
