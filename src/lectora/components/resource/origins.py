# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""origin 解析：``<path> + ctx → 内容``。

这里是**唯一**知道「URI 语义如何映射到真实资源」的地方：

    assets/<...>               -> Path      （FS 布局由 AssetRef.locate 决定）
    assets/<...>$a.b / @a.b    -> value     （已取好的字段值，不由 Runner 解释）
    content/<rel>              -> Chapter   （dict；目录与章节同类型）
    external/<url>             -> str
    config/exports[$formats]   -> JsonFile | value
    fonts/local                -> list[FontFace]（本机字体清单；只读本机目录）
    task/item/<kind>/<key>     -> JsonFile | value
    task/item/<kind>/<key>/<f> -> Path      （来自 task data 的 files）
    task/list                  -> list[TaskSnapshot]
    task/types                 -> list[TaskTypeView]
    task/type/<type>/schema    -> TaskTypeSchema（按 params 动态计算字段）
    task/create/<type>         -> TaskCreated（按类型校验并创建提交任务）
    task/cancel/<kind>/<key>   -> TaskSnapshot（请求协作式取消）
    task/delete/<kind>/<key>   -> True（删除任务；运行中先取消、收尾后清理）
    security/tokens/<op>/...   -> TokenStr | dict | bool （token 管理；
                                  derive / query / test / covers / revoke / @self）
    contribution/<layer>/<verb>/...  -> dict | list[dict]（登记项管理；
                                  static=内置+插件声明只读 / dynamic=本地追加可增删）

产出什么**不由 Runner 意志转移**：Runner 只能判断收到的内容是否合法。

失败一律抛 ``ResourceError``（``ValueError`` 子类，携带语义码
``ERROR_CODE_*``），由 ``UriRegistry.resolve`` 翻成携带 ``code`` 的
error Response。裸 ``ValueError`` 会被归类为 ``not_found``。
"""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import (TYPE_CHECKING, Any, Callable, NotRequired, Optional,
                    TypedDict, cast)

from lectora.components.config.adapters import to_bool
from lectora.utils.console import get_logger, warn_once
from lectora.utils.identifier import BUILTIN_NAMESPACE, Identifier
from lectora.utils.paths import has_dotdot, is_contained
from lectora.core.session import Session, SessionError
from lectora.typecheck import FreeDict
from lectora.utils.json_file import JsonFile
from .types import (ERROR_CODE_BUSY, ERROR_CODE_INTERNAL, ERROR_CODE_MALFORMED,
                    ERROR_CODE_NOT_FOUND, ERROR_CODE_UNAUTHENTICATED,
                    ERROR_CODE_UNAUTHORIZED, ERROR_CODE_UNSUPPORTED, Chapter,
                    ResourceError, Url)

if TYPE_CHECKING:  # 仅类型：security 在运行期懒 import（避免循环）
    from lectora.components.plugin.contribution import (
        Contribution, ContributionRemovedView, ContributionView,
        ContributionWriteView)
    from lectora.components.resource.fonts import FontFace
    from lectora.components.security import (SecurityManager, TokenDigest,
                                           TokenInfo, TokenLike, TokenStr)
    from lectora.components.task import TaskSnapshot

_log = get_logger("resource.origins")

__all__ = [
    "AssetRef", "parse_resource", "BUILTIN_ORIGIN_RESOLVERS",
    "register_builtin_origins", "is_contained",
]




# =========================================================================== #
# assets：URI 语义 → FS 布局（唯一映射点）
# =========================================================================== #

@dataclass(frozen=True)
class AssetRef:
    """assets 资源的语义引用。

    ``key`` 是 URI 里的**定位段原文**，形态按 category 定；拆解与校验
    集中在 :meth:`_join`（唯一映射点）：

        sources -> ``local/sources/<ns>/<name>/<rel>``  key = ``ns:name``
        plugins -> ``local/plugins/<ns>/<rel>``         key = ``ns``（单段）
        modules -> ``local/modules/<ns>/<name>/<rel>``  key = ``ns:name``
        shared  -> ``shared/<name>/<rel>``              key = ``name``（单段）
        cache   -> ``cache/<rel>``                      key = None
        local   -> ``local/<rel>``                      key = None
        raw     -> ``<rel>``                            key = None（老 API 兼容）
    """
    category: str               # sources / plugins / modules / shared / cache / local / raw
    key: Optional[str]          # 定位段原文（sources / modules 为 ns:name）
    rel: str                    # 相对 category root 的路径
    dot_path: tuple[str, ...] = ()

    def _two(self) -> list[str]:
        """``ns:name`` → 两级目录名。"""
        ns, sep, name = (self.key or "").partition(":")
        if not sep or not ns or not name:
            raise ResourceError(
                f"{self.category} 的 key 应为 ns:name：{self.key!r}",
                code=ERROR_CODE_MALFORMED)
        return [ns, name]

    def _one(self) -> str:
        """单段定位名。"""
        if not self.key:
            raise ResourceError(f"{self.category} 必须有 key",
                                code=ERROR_CODE_MALFORMED)
        return self.key

    def _join(self, root: Path) -> Path:
        """category + key + rel → 拼接结果（**不含**任何包含性检查）。"""
        if self.category == "sources":
            return root.joinpath("local", "sources", *self._two(), self.rel)
        if self.category == "plugins":
            return root.joinpath("local", "plugins", self._one(), self.rel)
        if self.category == "modules":
            return root.joinpath("local", "modules", *self._two(), self.rel)
        if self.category == "shared":
            return root.joinpath("shared", self._one(), self.rel)
        if self.category == "cache":
            return root / "cache" / self.rel
        if self.category == "local":
            return root / "local" / self.rel
        if self.category == "raw":
            return root / self.rel
        raise ResourceError(f"未知 category：{self.category}",
                            code=ERROR_CODE_UNSUPPORTED)

    def locate(self, assets_dir: Path) -> Path:
        """URI 语义 -> FS 布局的唯一映射点（**带根目录约束**）。

        返回值仍是各 category 的拼接结果（形态不变）；结果必须落在
        ``assets_dir`` 内 —— ``..`` 与符号链接逃出根目录一律拒绝。
        """
        root = Path(assets_dir)
        target = self._join(root)
        if not is_contained(target, root):
            raise ResourceError(
                f"assets 路径越界：{target}",
                code=ERROR_CODE_MALFORMED,
                extra={"root": str(root)})
        return target


def _env() -> Session:
    """当前进程环境（CLI 启动注入的 Session）。

    环境缺失 → ``internal``：这是 core 层的装配错误，不是调用方参数错。
    """
    try:
        return Session.current()
    except SessionError as e:
        raise ResourceError(str(e), code=ERROR_CODE_INTERNAL) from e


def _no_dotdot(rel: str) -> None:
    """rel 不允许含 ``..`` 段（早失败，配合 :func:`is_contained` 兜底）。"""
    if has_dotdot(rel):
        raise ResourceError(f"assets 路径不允许 '..'：{rel!r}",
                            code=ERROR_CODE_MALFORMED)


def _split_dot(s: str, *, what: str) -> tuple[str, ...]:
    parts = tuple(p for p in s.split(".") if p)
    if not parts:
        raise ResourceError(f"{what} 为空：{s!r}",
                            code=ERROR_CODE_MALFORMED)
    return parts


def parse_resource(
    path: str,
    *,
    default_file: str = "constants.json",
) -> tuple[str, tuple[str, ...]]:
    """解析资源路径为 ``(file_rel, dot_path)``。"""
    raw = (path or "").strip().lstrip("/")
    if not raw:
        return (default_file, ())
    if raw.endswith("/"):
        d = raw.rstrip("/")
        return (f"{d}/{default_file}" if d else default_file, ())

    segs = raw.split("/")
    last = segs[-1]

    if last.startswith("@"):
        dot_str = last[1:]
        if "$" in dot_str:
            raise ResourceError(f"'@' 简写里不能再出现 '$'（path={path!r}）",
                               code=ERROR_CODE_MALFORMED)
        parts = _split_dot(dot_str, what="'@' 后字段路径")
        dirs = segs[:-1]
        file_rel = "/".join(dirs + [default_file]) if dirs else default_file
        return (file_rel, parts)

    if "@" in raw:
        raise ResourceError(
            f"'@' 只能出现在 path 开头或最后一段开头（path={path!r}）",
            code=ERROR_CODE_MALFORMED)

    if "$" in raw:
        file_part, _, dot_str = raw.partition("$")
        file_part = file_part.strip("/")
        if not file_part:
            raise ResourceError(f"'$' 前的文件路径为空（path={path!r}）",
                               code=ERROR_CODE_MALFORMED)
        parts = _split_dot(dot_str, what="'$' 后字段路径")
        return (file_part, parts)

    return (raw, ())


def _read_json_field(path: Path, dot_path: tuple[str, ...]) -> Any:
    """读 JSON 文件里的字段值（``$a.b`` / ``@a.b`` 的产出）。"""
    if not path.is_file():
        raise ResourceError(f"文件不存在：{path.name}",
                            code=ERROR_CODE_NOT_FOUND)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        raise ResourceError(f"读取失败：{e}",
                            code=ERROR_CODE_INTERNAL) from e
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ResourceError(f"JSON 非法：{e}",
                            code=ERROR_CODE_MALFORMED) from e
    return _dig(data, dot_path)


def _parse_assets_path(path: str) -> AssetRef:
    raw = (path or "").strip().lstrip("/")
    if not raw:
        raise ResourceError("assets path 为空", code=ERROR_CODE_MALFORMED)

    head, _, tail = raw.partition("/")
    if head == "sources":
        ident_str, _, rel_str = tail.partition("/")
        if not ident_str or not rel_str:
            raise ResourceError(f"sources 缺少 identifier/rel：{raw!r}",
                                code=ERROR_CODE_MALFORMED)
        ident = Identifier.parse(ident_str, default_namespace="builtin")
        file_rel, dot_path = parse_resource(rel_str)
        _no_dotdot(file_rel)
        return AssetRef(category="sources", key=ident.qualified,
                        rel=file_rel, dot_path=dot_path)

    if head == "plugins":
        ns_str, _, rel_str = tail.partition("/")
        if not ns_str or not rel_str:
            raise ResourceError(f"plugins 缺少 ns/rel：{raw!r}",
                                code=ERROR_CODE_MALFORMED)
        ident = Identifier.parse(ns_str)          # 裸名校验（保留字）
        if not ident.is_bare:
            raise ResourceError(f"plugins 的 ns 不能含 ':'：{raw!r}",
                                code=ERROR_CODE_MALFORMED)
        _no_dotdot(ident.name)
        file_rel, dot_path = parse_resource(rel_str)
        _no_dotdot(file_rel)
        return AssetRef(category="plugins", key=ident.name,
                        rel=file_rel, dot_path=dot_path)

    if head == "modules":
        ident_str, _, rel_str = tail.partition("/")
        if not ident_str or not rel_str:
            raise ResourceError(f"modules 缺少 identifier/rel：{raw!r}",
                                code=ERROR_CODE_MALFORMED)
        ident = Identifier.parse(ident_str, default_namespace="builtin")
        file_rel, dot_path = parse_resource(rel_str)
        _no_dotdot(file_rel)
        return AssetRef(category="modules", key=ident.qualified,
                        rel=file_rel, dot_path=dot_path)

    if head == "shared":
        name, _, rel_str = tail.partition("/")
        if not name:
            raise ResourceError(f"shared 缺少 name：{raw!r}",
                                code=ERROR_CODE_MALFORMED)
        file_rel, dot_path = parse_resource(rel_str)
        _no_dotdot(file_rel)
        return AssetRef(category="shared", key=name,
                        rel=file_rel, dot_path=dot_path)

    if head in ("cache", "local"):
        file_rel, dot_path = parse_resource(tail)
        _no_dotdot(file_rel)
        return AssetRef(category=head, key=None,
                        rel=file_rel, dot_path=dot_path)

    # 任意路径：category="raw"，rel=raw
    file_rel, dot_path = parse_resource(raw)
    _no_dotdot(file_rel)
    return AssetRef(category="raw", key=None,
                    rel=file_rel, dot_path=dot_path)


def _resolve_assets(path: str, params: FreeDict,
                    token: "TokenLike | None" = None) -> Any:
    """``assets/...`` -> ``Path``；带 ``$`` / ``@`` -> 字段值。"""
    from lectora.components.paths.component import PathsComponent

    ref = _parse_assets_path(path)
    assets_dir = _env().get[PathsComponent]().assets_dir
    p = ref.locate(Path(assets_dir))
    if ref.dot_path:
        return _read_json_field(p, ref.dot_path)
    return p


# =========================================================================== #
# content：Chapter（目录与章节同类型）
# =========================================================================== #

#: ``library://`` 的只读查询：``LibraryRunner`` 只消费 rel，不看正文。
#: 这些 query 必须走 ``load=False`` —— 否则「数一下有多少篇」会把占位符整本
#: 抓下来（列表页一次问几十个节点，就是几十本）。
_NO_LOAD_QUERIES = ("children", "search", "count", "nav")


def _resolve_content(path: str, params: FreeDict,
                     token: "TokenLike | None" = None) -> Chapter:
    """``content/...`` → Chapter。

    ``raw=1``：只给磁盘上的原始内容（不渲染 HTML / 纯文本，**不触发占位符
    展开**），供 CLI 读与导出目标枚举这类"要原文、不要副作用"的调用方。
    ``library://`` 的统计 / 导航 query 同理：只要 rel。
    """
    from lectora.components.content.component import LibraryComponent

    rel = (path or "").strip("/")
    lib = _env().get[LibraryComponent]()
    raw = to_bool(params.get("raw"))
    if raw or str(params.get("query") or "").strip() in _NO_LOAD_QUERIES:
        ch = lib.vfs.read(rel, load=False)
        if ch is None:
            raise ResourceError(f"章节不存在：{rel}",
                                code=ERROR_CODE_NOT_FOUND)
        if not raw:
            # library 的只读查询只用到 rel：正文、祖先链都不必算
            return cast(Chapter, {"path": rel, "is_dir": ch.is_volume})
        return cast(Chapter, {
            "path": rel,
            "name": rel.rsplit("/", 1)[-1] if "/" in rel else rel,
            "title": ch.title,
            "meta": dict(ch.meta),
            "body": ch.body,
            "chain": lib.dir_chain(rel),
            "is_dir": ch.is_volume,
        })
    ch = lib.get_md(rel, token=token)
    if ch is None:
        raise ResourceError(f"章节不存在：{rel}",
                            code=ERROR_CODE_NOT_FOUND)
    return cast(Chapter, ch)


# =========================================================================== #
# external
# =========================================================================== #

def _resolve_external(path: str, params: FreeDict,
                      token: "TokenLike | None" = None) -> Url:
    s = (path or "").strip().lstrip("/")
    if not s:
        raise ResourceError("external path 为空", code=ERROR_CODE_MALFORMED)
    return Url(urllib.parse.unquote(s))


# =========================================================================== #
# config：配置内容（json）
# =========================================================================== #

def _config_data(name: str) -> tuple[FreeDict, Path]:
    from lectora.components.catalog.component import FormatsComponent
    from lectora.components.config.component import ConfigComponent

    env = _env()
    if name in ("exports", "export", "formats"):
        files = list(env.get[ConfigComponent]().snapshot.export_config)
        return ({"formats": env.get[FormatsComponent]().require()},
                Path(files[0]) if files else Path("config/exports.json"))
    raise ResourceError(f"未知 config：{name}", code=ERROR_CODE_NOT_FOUND)


def _resolve_config(path: str, params: FreeDict,
                    token: "TokenLike | None" = None) -> Any:
    raw = (path or "").strip().lstrip("/")
    if not raw:
        raise ResourceError("config path 为空", code=ERROR_CODE_MALFORMED)
    main, _, dot_str = raw.partition("$")
    data, cpath = _config_data(main.strip("/"))
    if not dot_str:
        return JsonFile(cpath, data)
    parts = _split_dot(dot_str, what="'$' 后字段路径")
    return _dig(data, parts)


# =========================================================================== #
# fonts：本机字体清单
# =========================================================================== #

def _resolve_fonts(path: str, params: FreeDict,
                   token: "TokenLike | None" = None) -> list[FontFace]:
    """``fonts/local`` → 本机字体清单（``list[FontFace]``，见 ``resource.fonts``）。

    只读本机字体目录、不联网；清单是**建议值**：任意族名 / 任意
    ``.ttf/.ttc/.otf`` 路径仍然可用。
    """
    raw = (path or "").strip().strip("/").lower()
    if raw != "local":
        raise ResourceError(f"未知 fonts 资源：{raw or '(空)'}",
                            code=ERROR_CODE_NOT_FOUND)
    from .fonts import local_fonts
    return local_fonts()


# =========================================================================== #
# task：item -> JsonFile / value / Path；new -> 创建并返回 URI
# =========================================================================== #

def _dig(data: Any, parts: tuple[str, ...]) -> Any:
    """点路径取值（``$a.b`` / ``@a.b`` 的**唯一**实现）。

    报错精确到"最深的存在前缀"（``a.b`` 缺 b 时报 ``a.b``）—— 因此这里
    不用 dotty（它的 KeyError 丢掉了前缀信息）。写值/存在性判断仍用
    dotty（``json_file.py``、``config.py`` 的 ``-c`` 覆盖）。
    """
    cur = data
    for i, p in enumerate(parts):
        if not isinstance(cur, dict) or p not in cur:
            raise ResourceError(f"字段不存在：{'.'.join(parts[:i + 1])}",
                                code=ERROR_CODE_NOT_FOUND)
        cur = cur[p]
    return cur


def _task_file(label: str) -> Path:
    """任务数据的落盘位置（仅作 JsonFile 的 path；不实际写盘）。"""
    from lectora.components.paths.component import PathsComponent

    return Path(_env().get[PathsComponent]().tasks_dir) / f"{label}.json"


def _task_manager() -> Any:
    """任务门面单例（延迟 import，避免 resource → tasks 的模块级依赖）。"""
    from lectora.components.task.component import TaskComponent

    return Session.current().get[TaskComponent]()


class RenewView(TypedDict):
    """token 续期策略视图（``token.renew``）。"""
    allowed: bool
    max_duration: float
    max_expires_at: float


class TokenInfoView(TypedDict):
    """``security/tokens/query`` 等返回的单条 token 视图（封闭键）。"""
    kind: str
    name: str                       # token 文本里的限定名
    permissions: list[str]
    note: str
    issued_at: float
    expires_at: float
    parent: str
    renew: RenewView
    digest: NotRequired[str]         # 仅 list / @digest 视图返回


def _task_item(segs: list[str], dot_path: tuple[str, ...],
               params: FreeDict) -> Any:
    """item/<type>/<id>[/<fname>]：任务数据 -> JsonFile / value / Path。"""
    if len(segs) < 2:
        raise ResourceError("task/item 缺少 type 或 id",
                            code=ERROR_CODE_MALFORMED)
    ttype = urllib.parse.unquote(segs[0])
    tid = urllib.parse.unquote(segs[1])
    rest = [urllib.parse.unquote(s) for s in segs[2:] if s]

    task = _task_manager().get(ttype, tid)
    if task is None:
        raise ResourceError(f"任务不存在：{tid}",
                            code=ERROR_CODE_NOT_FOUND)
    data = task.snapshot

    # 产物：从快照的 files（dict[str, str]）里取；这里包回 Path
    if rest:
        files = data.get("files") or {}
        fname = "/".join(rest)
        p = files.get(fname) if isinstance(files, dict) else None
        if p is None:
            raise ResourceError(f"任务 {tid} 没有产物：{fname}",
                                code=ERROR_CODE_NOT_FOUND)
        path = Path(p)
        # 产物必须落在该任务的 product 目录内（防快照被写坏越界读）。
        # 用 product_path（不建目录）：只读查询不得复活已清理的目录。
        if not is_contained(path, task.product_path()):
            raise ResourceError(f"产物路径越界：{path}",
                                code=ERROR_CODE_MALFORMED)
        if not path.is_file():
            raise ResourceError(f"任务 {tid} 的产物已清理：{fname}",
                                code=ERROR_CODE_NOT_FOUND)
        task.touch_product()
        return path

    if dot_path:
        return _dig(data, dot_path)
    return JsonFile(_task_file(f"task-{ttype}-{tid}"), data)


_TASK_TYPE_CODES: dict[str, str] = {
    "malformed": ERROR_CODE_MALFORMED,
    "not_found": ERROR_CODE_NOT_FOUND,
    "unsupported": ERROR_CODE_UNSUPPORTED,
    "internal": ERROR_CODE_INTERNAL,
    "unauthorized": ERROR_CODE_UNAUTHORIZED,
    "unauthenticated": ERROR_CODE_UNAUTHENTICATED,
}


def _task_type_error(exc: Any) -> ResourceError:
    """任务类型错误 → 携带语义码的 ``ResourceError``。"""
    code = _TASK_TYPE_CODES.get(str(getattr(exc, "code", "") or ""),
                                ERROR_CODE_MALFORMED)
    return ResourceError(str(exc), code=code)


def _task_params(params: FreeDict) -> FreeDict:
    """``params`` 查询体规整：缺省 → ``{}``；非对象 → malformed。"""
    raw = params.get("params")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ResourceError("params 必须是对象", code=ERROR_CODE_MALFORMED)
    return cast(FreeDict, raw)


def _task_type_schema(segs: list[str], params: FreeDict,
                      token: "TokenLike | None") -> Any:
    from lectora.components.task.types import (TaskTypeError, get_task_type)

    if not segs:
        raise ResourceError("task/type 缺少类型", code=ERROR_CODE_MALFORMED)
    type_id = urllib.parse.unquote(segs[0])
    try:
        task_type = get_task_type(type_id)
        return task_type.schema(_task_params(params), token=token)
    except TaskTypeError as e:
        raise _task_type_error(e) from e


def _task_create(segs: list[str], params: FreeDict,
                 token: "TokenLike | None") -> Any:
    from lectora.components.task.types import TaskTypeError, get_task_type

    if not segs:
        raise ResourceError("task/create 缺少类型", code=ERROR_CODE_MALFORMED)
    type_id = urllib.parse.unquote(segs[0])
    copy_to = str(params.get("copy_to") or "")
    try:
        task_type = get_task_type(type_id)
        return task_type.create(_task_params(params), token=token,
                                copy_to=copy_to)
    except TaskTypeError as e:
        raise _task_type_error(e) from e


def _task_list(params: FreeDict) -> list[TaskSnapshot]:
    """list?kind=&state=：任务快照列表（只读）。"""
    return _task_manager().list(
        kind=str(params.get("kind") or params.get("type") or ""),
        state=str(params.get("state") or ""))


def _task_cancel(segs: list[str]) -> FreeDict:
    """cancel/<kind>/<key>：请求取消（协作式），返回取消后的快照。"""
    if len(segs) < 2:
        raise ResourceError("task/cancel 缺少 kind 或 key",
                            code=ERROR_CODE_MALFORMED)
    kind = urllib.parse.unquote(segs[0])
    key = urllib.parse.unquote(segs[1])
    mgr = _task_manager()
    task = mgr.get(kind, key)
    if task is None:
        raise ResourceError(f"任务不存在：{key}", code=ERROR_CODE_NOT_FOUND)
    mgr.cancel(task)
    return dict(task.snapshot)


def _task_delete(segs: list[str]) -> bool:
    """delete/<kind>/<key>：删除任务（结束态立刻清；运行态先取消再清理）。"""
    if len(segs) < 2:
        raise ResourceError("task/delete 缺少 kind 或 key",
                            code=ERROR_CODE_MALFORMED)
    kind = urllib.parse.unquote(segs[0])
    key = urllib.parse.unquote(segs[1])
    if not _task_manager().delete(kind, key):
        raise ResourceError(f"任务不存在：{key}", code=ERROR_CODE_NOT_FOUND)
    return True


def _resolve_task(path: str, params: FreeDict,
                  token: "TokenLike | None" = None) -> Any:
    raw = (path or "").strip().lstrip("/")
    if not raw:
        raise ResourceError("task path 为空", code=ERROR_CODE_MALFORMED)
    main, _, dot_str = raw.partition("$")
    dot_path = _split_dot(dot_str, what="'$' 后字段路径") if dot_str else ()
    segs = [s for s in main.split("/") if s]

    head = segs[0]
    if head == "types":
        from lectora.components.task.types import list_task_types
        return list_task_types()
    if head == "type":
        return _task_type_schema(segs[1:], params, token)
    if head == "create":
        return _task_create(segs[1:], params, token)
    if head == "item":
        return _task_item(segs[1:], dot_path, params)
    if head == "list":
        return _task_list(params)
    if head == "cancel":
        return _task_cancel(segs[1:])
    if head == "delete":
        return _task_delete(segs[1:])
    raise ResourceError(f"未知 task 路径：{path}",
                        code=ERROR_CODE_UNSUPPORTED)


# =========================================================================== #
# security：token 管理（derive / query / test / revoke / @self）
# =========================================================================== #

def _security_manager() -> Any:
    """当前 SecurityManager 单例（延迟 import 避免循环）。"""
    from lectora.components.security.component import SecurityComponent

    return Session.current().get[SecurityComponent]()


def _sec_derive(rest: list[str], params: FreeDict,
                token: "TokenLike | None", sec: Any) -> TokenStr:
    """``tokens/derive/<tokenKind>[/<name>]/?permissions=a,b[&ttl=...]``。

    由**当前调用者**的 token 派生（唯一发放入口 ``SecurityManager.derive``）：
    ``name`` 是相对调用者名字的一段（缺省 = manager 生成随机段，子名仍是
    调用者名字的后代）；``permissions`` 必须是调用者已授权的子集；
    ``kind=root`` 禁止 —— ROOT 是启动级凭证，不可经 URI 复制。
    """
    from lectora.components.security import TokenKind, TokenStr

    if not rest or rest[0] == "@self":
        raise ResourceError("derive 需要 <tokenKind>[/<name>] 形态",
                            code=ERROR_CODE_MALFORMED)
    try:
        kind = TokenKind(rest[0])
    except ValueError:
        raise ResourceError(f"未知 tokenKind：{rest[0]!r}",
                            code=ERROR_CODE_MALFORMED) from None
    if kind is TokenKind.ROOT:
        raise ResourceError("root 是启动级凭证，"
                            "不可经 URI 派生",
                            code=ERROR_CODE_UNSUPPORTED)

    name = urllib.parse.unquote("/".join(rest[1:])).strip("/") or None

    perms_raw = str(params.get("permissions") or "")
    permissions = [p.strip() for p in perms_raw.split(",") if p.strip()]
    if not permissions:
        raise ResourceError("缺少 permissions 参数（逗号分隔的通配符列表）",
                            code=ERROR_CODE_MALFORMED)

    ttl = None
    ttl_raw = str(params.get("ttl") or "").strip()
    if ttl_raw:
        try:
            ttl = float(ttl_raw)
        except ValueError:
            raise ResourceError(f"ttl 非法：{ttl_raw!r}",
                                code=ERROR_CODE_MALFORMED) from None
        if not math.isfinite(ttl) or ttl < 0:
            raise ResourceError(f"ttl 非法：{ttl_raw!r}",
                                code=ERROR_CODE_MALFORMED)

    if token is None or sec.lookup(token) is None:
        raise ResourceError("缺少或未识别的调用者 token",
                            code=ERROR_CODE_UNAUTHENTICATED)
    note = str(params.get("note") or "")
    renew = None
    if str(params.get("renew") or "").strip().lower() in (
            "1", "true", "yes", "on"):
        from lectora.components.security import RenewPolicy

        try:
            max_duration = float(params.get("renew_max_duration") or 0.0)
            max_expires_at = float(params.get("renew_max_expires_at") or 0.0)
            renew = RenewPolicy(allowed=True, max_duration=max_duration,
                                max_expires_at=max_expires_at)
        except (TypeError, ValueError) as e:
            raise ResourceError(
                f"续期策略参数非法：{e}",
                code=ERROR_CODE_MALFORMED) from None
    try:
        tok = sec.derive(token, permissions, kind=kind, name=name, ttl=ttl,
                         note=note, renew=renew)
    except ValueError as e:
        raise ResourceError(str(e),
                            code=ERROR_CODE_UNAUTHORIZED) from e
    return TokenStr(tok)                 # 出界（URI 响应）：token → 文本


def _sec_view(info: Any, *, include_digest: bool = False) -> TokenInfoView:
    """TokenInfo → 对外元数据视图（含 ``renew`` 续期策略）。"""
    policy = info.renew
    view: TokenInfoView = {
        "kind": info.kind.value,
        "name": info.name,
        "permissions": list(info.permissions),
        "note": info.note,
        "issued_at": info.issued_at,
        "expires_at": info.expires_at,
        "parent": info.parent,
        "renew": {
            "allowed": bool(policy.allowed),
            "max_duration": float(policy.max_duration),
            "max_expires_at": float(policy.max_expires_at),
        },
    }
    if include_digest:
        view["digest"] = str(info.digest)
    return view


def _sec_info(name: str, sec: Any) -> "TokenInfo":
    """按限定名取元数据；不存在 → ``not_found``。"""
    info = sec.lookup_name(name)
    if info is None:
        raise ResourceError(f"token 不存在：{name}",
                            code=ERROR_CODE_NOT_FOUND)
    return info


def _sec_renew_name(name: str, sec: Any) -> TokenInfoView:
    """续期：成功返回**新的**元数据视图（不可续期 → unauthorized）。"""
    info = sec.renew_name(name)
    if info is None:
        raise ResourceError("token 不可续期（未授权续期 / 已过期 / 超出上限）",
                            code=ERROR_CODE_UNAUTHORIZED)
    return _sec_view(info)


def _sec_digest_target(rest: list[str], sec: "SecurityManager"
                       ) -> "TokenDigest":
    """``@digest/<digestPrefix>`` → TokenDigest（digest 前缀全局唯一匹配）。"""
    if len(rest) != 2 or rest[0] != "@digest":
        raise ResourceError("@digest 形态：@digest/<digestPrefix>",
                            code=ERROR_CODE_MALFORMED)
    wanted = urllib.parse.unquote(rest[1]).strip()
    if not wanted:
        raise ResourceError("@digest 缺少 digest",
                            code=ERROR_CODE_MALFORMED)
    try:
        digest = sec.find_digest(wanted)
    except ValueError as e:
        raise ResourceError(str(e), code=ERROR_CODE_MALFORMED) from e
    if digest is None:
        raise ResourceError(f"token 不存在：{wanted}",
                            code=ERROR_CODE_NOT_FOUND)
    return digest


def _resolve_security(path: str, params: FreeDict,
                      token: "TokenLike | None" = None) -> Any:
    """``security/tokens/<op>/...``：URI 化的 token 管理。

    URI 形态（统一 origin=security、runner=get，与 task 先例一致）：

        tokens/derive/<tokenKind>[/<name>]/?permissions=a,b[&ttl=s]
            派生：父 = 当前调用者 token；``name`` 是相对调用者名字的一段，
            缺省 = manager 生成随机段；permissions 必须是其授权
            子集；kind=root 禁止（ROOT 是启动级凭证，不可复制）。
        tokens/query/<name>
            返回该 token 的元数据（digest 口径之外的公开项）。
        tokens/test/<name>/?uri=xxx
            返回 bool：该 token 是否授权 uri。
        tokens/covers/<name>/?permissions=a,b
            返回 bool：该 token 是否**完整覆盖**这些权限模式（逐条都要
            覆盖；保守判定，证明不了即 False）。供网页端「权限组可用性」
            标记使用。
        tokens/renew/<name>
            按 token 自身的续期策略延长有效期；返回**新的**元数据视图
            （含 ``expires_at`` 与 ``renew`` 子对象）。不可续期（未授予
            策略 / 已过期 / 已达绝对上限）→ unauthorized。
        tokens/revoke/<name>
            按**名字区**撤销：该名及其全部后代。没有单枚撤销。
            返回 bool（是否移除了 token）。鉴权同其它操作：URI 必须被
            调用者的权限模式覆盖（``@self`` 走调用者自己的名字区）。
        tokens/<op>/@self
            目标锁定为当前调用者自身的 token（避免把凭证明文写进 URI）。
        tokens/query/@digest/<digestPrefix>
            按 digest 前缀查单条（至少 8 位，全局唯一）。

    目标一律用**限定名**寻址（名字唯一，不是密文）：授权按 URI 模式匹配
    （gitignore 风格通配符），名字是字面路径段，天然形成区域 —— 持
    ``.../revoke/component/cli/**`` 模式的 token 只能操作该名字区。
    ``@self`` 同样受 ``.../<op>/@self`` 模式显式授权约束。
    """
    raw = (path or "").strip("/")
    segs = [s for s in raw.split("/") if s]
    if len(segs) < 2 or segs[0] != "tokens":
        raise ResourceError(f"security 路径非法：{path!r}",
                            code=ERROR_CODE_MALFORMED)
    op = segs[1]
    rest = segs[2:]
    sec = _security_manager()

    if op == "list":
        if rest:
            raise ResourceError("list 不接受路径参数",
                                code=ERROR_CODE_MALFORMED)
        from lectora.components.security import TokenKind
        kind = None
        kind_raw = str(params.get("kind") or "").strip()
        if kind_raw:
            try:
                kind = TokenKind(kind_raw)
            except ValueError:
                raise ResourceError(f"未知 tokenKind：{kind_raw!r}",
                                    code=ERROR_CODE_MALFORMED) from None
        name = str(params.get("name") or "").strip()
        return [_sec_view(i, include_digest=True)
                for i in sec.infos(name=name, kind=kind)]

    if op == "prune":
        if rest:
            raise ResourceError("prune 不接受路径参数",
                                code=ERROR_CODE_MALFORMED)
        return sec.purge_expired()

    if op == "derive":
        return _sec_derive(rest, params, token, sec)

    if op == "revoke":
        # 撤销粒度只有名字区：`revoke/<name>` 撤该名及其全部后代；`@self`
        # 是"调用者自己的名字区"（叶子 token 即等于撤自身）。鉴权仍在
        # ``resolve``：URI 必须被调用者的权限模式覆盖。
        if rest[:1] == ["@digest"]:
            raise ResourceError("撤销只按名字区：不支持 @digest",
                                code=ERROR_CODE_UNSUPPORTED)
        if rest == ["@self"]:
            if token is None:
                raise ResourceError("缺少调用者 token（@self）",
                                    code=ERROR_CODE_UNAUTHENTICATED)
            info = sec.lookup(token)
            if info is None:
                raise ResourceError("token 不存在", code=ERROR_CODE_NOT_FOUND)
            return sec.revoke(info.name)
        target_name = urllib.parse.unquote("/".join(rest)).strip("/")
        if not target_name:
            raise ResourceError("缺少目标名字区",
                                code=ERROR_CODE_MALFORMED)
        return sec.revoke(target_name)

    if op in ("query", "test", "covers", "renew"):
        if rest[:1] == ["@digest"]:
            if op != "query":
                raise ResourceError(
                    "只有 query 支持 @digest（不得发放/续期/提权）",
                    code=ERROR_CODE_UNSUPPORTED)
            digest = _sec_digest_target(rest, sec)
            info = sec.lookup_digest(digest)
            if info is None:
                raise ResourceError("token 不存在", code=ERROR_CODE_NOT_FOUND)
            return _sec_view(info, include_digest=True)
        if rest == ["@self"]:
            if token is None:
                raise ResourceError("缺少调用者 token（@self）",
                                    code=ERROR_CODE_UNAUTHENTICATED)
            info = sec.lookup(token)
            if info is None:
                raise ResourceError("token 不存在", code=ERROR_CODE_NOT_FOUND)
        else:
            # 名字即身份：URI 里放限定名，不放 token 密文
            target_name = urllib.parse.unquote("/".join(rest)).strip("/")
            if not target_name:
                raise ResourceError("缺少目标 token 名字",
                                    code=ERROR_CODE_MALFORMED)
            info = _sec_info(target_name, sec)
        if op == "renew":
            return _sec_renew_name(info.name, sec)
        if op == "query":
            return _sec_view(info)
        if op == "test":
            uri = str(params.get("uri") or "")
            if not uri:
                raise ResourceError("缺少 uri 参数",
                                    code=ERROR_CODE_MALFORMED)
            denial = sec.check_info(info, uri)
            return denial is None
        if op == "covers":
            raw = str(params.get("permissions") or "")
            wanted = [p.strip() for p in raw.split(",") if p.strip()]
            if not wanted:
                raise ResourceError(
                    "缺少 permissions 参数（逗号分隔的通配符列表）",
                    code=ERROR_CODE_MALFORMED)
            return sec.covers_info(info, wanted)

    raise ResourceError(f"未知 security 操作：{op}",
                        code=ERROR_CODE_UNSUPPORTED)


# =========================================================================== #
# contribution：统一登记项的管理面（静态声明 / 本地动态层）
# =========================================================================== #

#: 层 → 允许的动作。静态层（内置 + 插件声明）只读；动态层（本地追加）可增删。
_CONTRIB_VERBS: dict[str, tuple[str, ...]] = {
    # all = 合并读（静态 + 动态，动态覆盖静态）；写动作只在 dynamic
    "all": ("list", "info"),
    "static": ("list", "info"),
    "dynamic": ("list", "info", "new", "remove"),
}


def _payload_view(kind: str, data: Any) -> Any:
    """视图里的 ``data``：换成能 JSON 化的形态（钻字段也钻它）。

    - 模块：``Module`` → :meth:`ModuleManifest.view`（``ModuleView``，dict）；
    - 脚本：``PluginScript`` → 它的 ``ScriptManifest``（``run`` 是函数，不能进 JSON）；
    - 其余 dataclass（``SourceInfo`` / ``BundleManifest``）→ ``asdict``；
    - 本来就是 dict / 其它 → 原样（解析 JSON 的路径天然可序列化）。
    """
    import dataclasses

    from lectora.components.plugin.contribution import KIND_MODULE, KIND_SCRIPT

    # manifest 只取一次：is_dataclass 会把 data 收窄成 DataclassInstance，
    # 再从它上面取属性静态检查器认不出（且 asdict 只吃实例、不吃类）。
    manifest = getattr(data, "manifest", None)
    if kind == KIND_MODULE and manifest is not None:
        return manifest.view()
    if dataclasses.is_dataclass(data) and not isinstance(data, type):
        if kind == KIND_SCRIPT and manifest is not None:
            return dataclasses.asdict(manifest)
        return dataclasses.asdict(data)
    return data


def _contrib_view(c: Any) -> ContributionView:
    """贡献 → 对外视图（``id`` / ``name`` / ``desc`` 三件套，见 ContributionView）。

    ``name`` 是**人读名原样**（可空）—— 回落 id 是消费方的事、在展示层做，
    视图不代劳；代劳了就再也看不出「这条到底有没有名字」。
    """
    return {
        "id": c.ident.qualified,
        "name": c.name,
        "desc": c.description,
        "kind": c.kind,
        "ns": c.ident.namespace,
        "source": c.source,
        "data": _payload_view(c.kind, c.data),
    }


def _contrib_write_view(c: Any, *, replaced: bool) -> ContributionWriteView:
    view = _contrib_view(c)
    return {
        "id": view["id"], "name": view["name"], "desc": view["desc"],
        "kind": view["kind"], "ns": view["ns"], "source": view["source"],
        "data": view["data"], "replaced": replaced,
    }


def _contrib_registry() -> Any:
    """插件登记表；没环境 / 插件未启用 → ``None``（静态层退化为「只有内置」）。"""
    from lectora.components.plugin.component import PluginRegistryComponent

    env = Session.maybe_current()
    if env is None:
        warn_once(_log, "origins.no-session",
                  "环境缺失：贡献登记表退化为「只有内置贡献」")
        return None
    return env.maybe[PluginRegistryComponent]()


def _contrib_data_dir() -> Path:
    """``data/`` 根（动态层落点）。环境缺失 → internal（不是静默空表）。"""
    from lectora.components.paths.component import PathsComponent

    env = Session.maybe_current()
    if env is None:
        raise ResourceError("contribution 需要 Session（data 目录）",
                            code=ERROR_CODE_INTERNAL)
    return Path(env.get[PathsComponent]().data_dir)


def _builtin_contribs(kind: str) -> list[Contribution]:
    """内置模块的静态贡献（``static/.../module/builtin/*``）。

    惰性 import 内置模块以取描述 —— 单条失败只记 warning 并跳过，不让一条坏
    模块毁掉整张表。
    """
    from lectora.components.module.registry import ModuleRegistry
    from lectora.components.plugin.contribution import KIND_MODULE, SOURCE_BUILTIN, Contribution

    if kind != KIND_MODULE:
        return []
    registry = ModuleRegistry()
    out: list[Contribution] = []
    for name in registry.list_builtin():
        try:
            mod = registry.get(name)
        except Exception as e:                  # noqa: BLE001（列表尽力而为）
            _log.warning("内置模块 %s 加载失败，已跳过：%s", name, e)
            continue
        out.append(Contribution(
            kind=KIND_MODULE, ident=Identifier(BUILTIN_NAMESPACE, name),
            data=mod, name=mod.manifest.name,
            description=mod.manifest.description,
            source=SOURCE_BUILTIN))
    return out


def _static_contribs(kinds: list[str]) -> list[Contribution]:
    """静态层：内置 + 插件声明（登记表里 ``source`` 不是动态层的那些）。"""
    from lectora.components.plugin.contribution import is_dynamic

    reg = _contrib_registry()
    out: list[Contribution] = []
    for kind in kinds:
        out.extend(_builtin_contribs(kind))
        if reg is not None:
            out.extend(c for c in reg.contributions.list(kind)
                       if not is_dynamic(c))
    return out


def _dynamic_namespaces(data_dir: Path) -> list[str]:
    """``data/plugins/*/contributions.json`` 的插件名（``list`` 不带 ns 时用）。"""
    from lectora.components.plugin.overlay import FILENAME
    from lectora.components.plugin.settings import plugins_root

    root = plugins_root(data_dir)
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if (p / FILENAME).is_file())


def _dynamic_contribs(ns: str, kinds: list[str]) -> list[Contribution]:
    """动态层：**现场读文件**（不读登记表快照 —— 写完要立刻看得到）。"""
    from lectora.components.plugin.overlay import load_overlay

    data_dir = _contrib_data_dir()
    names = [ns] if ns else _dynamic_namespaces(data_dir)
    out: list[Any] = []
    for one in names:
        out.extend(c for c in load_overlay(data_dir, one) if c.kind in kinds)
    return out


def _all_contribs(ns: str, kinds: list[str]) -> list[Contribution]:
    """合并读：静态 + 动态，按 ``(kind, ns, bare)`` 去重、**动态层覆盖静态层**。

    与加载期 ``loader._merge_overlay`` 同一套覆盖语义（用户本地决定优先）；
    差别是这里**现场读文件** —— 刚写进去的条目立刻看得到，不必重启。
    """
    merged: dict[tuple[str, str, str], Contribution] = {}
    for c in _static_contribs(kinds):
        if ns and c.ident.namespace != ns:
            continue
        merged[(c.kind, c.ident.namespace, c.ident.name)] = c
    for c in _dynamic_contribs(ns, kinds):
        merged[(c.kind, c.ident.namespace, c.ident.name)] = c
    return sorted(merged.values(),
                  key=lambda c: (c.kind, c.ident.namespace, c.ident.name))


def _contrib_find(layer: str, spec: Any, ns: str, bare: str) -> Any:
    """按身份在某一层取一条（缺 ns/bare → malformed；没有 → not_found）。"""
    if spec is None or not ns or not bare:
        raise ResourceError(
            "需要完整形态：<layer>/<verb>/<kind>/<ns>/<bare>",
            code=ERROR_CODE_MALFORMED)
    if layer == "static":
        items = _static_contribs([spec.kind])
    elif layer == "dynamic":
        items = _dynamic_contribs(ns, [spec.kind])
    else:
        items = _all_contribs(ns, [spec.kind])
    for c in items:
        if c.ident.namespace == ns and c.ident.name == bare:
            return c
    raise ResourceError(f"{layer} 层没有这一条：{spec.kind} {ns}:{bare}",
                        code=ERROR_CODE_NOT_FOUND)


def _token_name(token: "TokenLike | None") -> str:
    """调用者 token 的限定名（不可识别 → 空串）。只用于日志。"""
    if token is None:
        return ""
    info = _security_manager().lookup(token)
    return str(info.name) if info is not None else ""


def _contrib_guard(kind: str) -> None:
    """写侧约束：**只放行数据型类别**（数据会被当配置执行，后果不对称）。

    命名空间由**签发期**钉死：脚本 token 的 contribution 写权限在
    ``derive_script_token`` 里按自身 ns 收敛，没钉死的模式在签发时就被丢弃，
    因此这里不再按调用者身份重复判断。
    """
    from lectora.components.plugin.kinds import KIND_SPECS, overlay_keys

    spec = KIND_SPECS.get(kind)
    if spec is None:
        raise ResourceError(f"未知贡献类别 {kind!r}",
                            code=ERROR_CODE_MALFORMED)
    if not spec.overlay_safe:
        raise ResourceError(
            f"类别 {spec.key!r} 不允许经动态层写入（只放行数据型类别："
            f"{'、'.join(overlay_keys())}）—— 数据文件不得注入可执行引用",
            code=ERROR_CODE_UNAUTHORIZED)


def _contrib_payload(params: FreeDict, ns: str, ident: Identifier,
                     kind: str) -> FreeDict:
    """``new`` 的载荷：``data``（JSON 文本或对象）+ 可选 ``description``。

    条目自带 ``name`` 时**必须**与 URI 身份一致（URI 是权威，条目不许自说自话）；
    落盘前把名字规范成限定名，条目因此自描述、读回来不会歧义。落盘形态按类别
    契约（``KindSpec.item_schema``）过一遍校验，别等回读时才暴露坏键。
    """
    raw = params.get("data")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ResourceError(f"data 不是合法 JSON：{e.msg}",
                                code=ERROR_CODE_MALFORMED) from e
    if not isinstance(raw, dict):
        raise ResourceError(
            "缺少 data，或它不是对象（应为条目 JSON 文本 / 对象）",
            code=ERROR_CODE_MALFORMED)
    item = dict(raw)
    raw_id = str(item.get("id") or "").strip()
    if raw_id:
        try:
            got = Identifier.parse(raw_id, default_namespace=ns)
        except ValueError as e:
            raise ResourceError(f"条目 id 非法：{raw_id!r}",
                                code=ERROR_CODE_MALFORMED) from e
        if got != ident:
            raise ResourceError(
                f"条目 id={raw_id!r} 与 URI 身份 {ident} 不一致",
                code=ERROR_CODE_MALFORMED)
    # name / description 只在条目自己没有时用 query 补齐（**不覆盖**条目自带值：
    # 数据源的人读名是书名，条目里往往已经是对的）
    if not str(item.get("name") or "").strip():
        human = str(params.get("name") or "").strip()
        if human:
            item["name"] = human
    if not str(item.get("description") or "").strip():
        desc = str(params.get("description") or "").strip()
        if desc:
            item["description"] = desc
    # 标识以 URI 段为权威（载荷里的 id 只允许一致），落盘写限定名
    item["id"] = ident.qualified
    from lectora.components.plugin.kinds import KIND_SPECS
    from lectora.typecheck import check_meta

    check_meta(item, KIND_SPECS[kind].item_schema,
               where=f"contribution:{ident}")
    return item


def _resolve_contribution(path: str, params: FreeDict,
                          token: "TokenLike | None" = None) -> Any:
    """``contribution/<layer>/<verb>/...``：URI 化的贡献登记项管理。

    URI 形态（统一 origin=contribution、runner=get，与 security / task 先例一致）::

        contribution/static/list[/<kind>[/<ns>]]
        contribution/static/info/<kind>/<ns>/<bare>
        contribution/dynamic/list[/<kind>[/<ns>]]
        contribution/dynamic/info/<kind>/<ns>/<bare>
        contribution/dynamic/new/<kind>/<ns>/<bare>?description=&data=
        contribution/dynamic/remove/<kind>/<ns>/<bare>

    - ``static`` = 内置 + 插件声明（**只读**）；``dynamic`` = 本地追加层
      （``data/plugins/<ns>/contributions.json``，可增删）；
    - 身份是 ``ns`` / ``bare`` 两段，视图里给 ``id = ns:bare``；
    - ``new`` 载荷在 query：``data``（条目 JSON 文本或对象）与可选 ``description``
      （条目自己没有描述时补上，写进文件、下次仍可见）；
    - 视图 ``{id, kind, ns, bare, description, source}``；``new`` 多一个
      ``replaced``，``remove`` 多一个 ``removed``；
    - **鉴权在 ``UriRegistry.resolve``**：调用者的权限模式必须覆盖本 URI，且
      ``get://contribution/...`` 不在任何默认权限集里（必须显式声明）。这里只做
      可写类别白名单（见 :func:`_contrib_guard`）；命名空间由签发期收敛。
    """
    from lectora.components.plugin.kinds import KIND_SPECS

    raw = (path or "").strip().lstrip("/")
    main, _, dot_str = raw.partition("$")
    dot_path = _split_dot(dot_str, what="'$' 后字段路径") if dot_str else ()
    segs = [urllib.parse.unquote(s) for s in main.split("/") if s]
    if len(segs) < 2:
        raise ResourceError(
            "contribution 路径形态：<layer>/<verb>[/<kind>[/<ns>[/<bare>"
            "[/<字段>…]]]]", code=ERROR_CODE_MALFORMED)
    layer, verb = segs[0].lower(), segs[1].lower()
    allowed = _CONTRIB_VERBS.get(layer)
    if allowed is None:
        raise ResourceError(
            f"未知层 {layer!r}（可用：{'、'.join(_CONTRIB_VERBS)}）",
            code=ERROR_CODE_MALFORMED)
    if verb not in allowed:
        raise ResourceError(
            f"{layer} 层不支持 {verb!r}（可用：{'、'.join(allowed)}）",
            code=ERROR_CODE_MALFORMED)

    kind = segs[2] if len(segs) > 2 else ""
    ns = segs[3] if len(segs) > 3 else ""
    bare = segs[4] if len(segs) > 4 else ""
    fields = tuple(segs[5:]) + dot_path          # info 的字段下钻（钻**载荷**）
    if fields and verb != "info":
        raise ResourceError("只有 info 支持字段下钻（/<字段>… 或 $点路径）",
                            code=ERROR_CODE_MALFORMED)
    spec = None
    if kind:
        spec = KIND_SPECS.get(kind)
        if spec is None:
            raise ResourceError(
                f"未知贡献类别 {kind!r}"
                f"（可用：{'、'.join(sorted(KIND_SPECS))}）",
                code=ERROR_CODE_MALFORMED)

    if verb == "list":
        kinds = [spec.kind] if spec is not None else sorted(KIND_SPECS)
        if layer == "static":
            items = _static_contribs(kinds)
        elif layer == "dynamic":
            items = _dynamic_contribs(ns, kinds)
        else:                        # all：静态 + 动态合并（动态层覆盖静态层）
            items = _all_contribs(ns, kinds)
        return [_contrib_view(c) for c in items
                if not ns or c.ident.namespace == ns]

    if verb == "info":
        c = _contrib_find(layer, spec, ns, bare)
        if fields:                   # 钻**载荷**字段
            return _dig(_payload_view(c.kind, c.data), fields)
        return _contrib_view(c)

    # ---- new / remove（动词表已保证只在动态层）---- #
    if not ns or not bare:
        raise ResourceError(
            f"{verb} 需要完整形态：<layer>/<verb>/<kind>/<ns>/<bare>",
            code=ERROR_CODE_MALFORMED)
    _contrib_guard(kind)
    try:
        ident = Identifier(ns, bare)
    except ValueError as e:
        raise ResourceError(f"身份非法：{ns}:{bare}（{e}）",
                            code=ERROR_CODE_MALFORMED) from e
    data_dir = _contrib_data_dir()

    if verb == "remove":
        from lectora.components.plugin.overlay import remove_overlay

        if not remove_overlay(data_dir, ns, kind, ident):
            raise ResourceError(f"动态层没有这一条：{ident}",
                                code=ERROR_CODE_NOT_FOUND)
        _log.info("动态贡献删除：%s %s（调用者 %s）", kind, ident,
                  _token_name(token) or "-")
        removed: ContributionRemovedView = {
            "id": ident.qualified, "kind": kind, "ns": ns, "bare": bare,
            "removed": True,
        }
        return removed

    from lectora.components.plugin.overlay import load_overlay, upsert_overlay

    replaced = any(c.kind == kind and c.ident.name == bare
                   for c in load_overlay(data_dir, ns))
    upsert_overlay(data_dir, ns, kind,
                   _contrib_payload(params, ns, ident, kind))
    # 写入后**回读**：视图反映文件里的真实内容，而不是「我们以为写了什么」
    view = _contrib_write_view(_contrib_find("dynamic", spec, ns, bare),
                               replaced=replaced)
    _log.info("动态贡献写入：%s %s（%s，调用者 %s）", kind, ident,
              "覆盖" if replaced else "新增", _token_name(token) or "-")
    return view


# =========================================================================== #
# 注册表
# =========================================================================== #

OriginResolver = Callable[[str, FreeDict, Optional["TokenLike"]], object]
"""``(path, query, caller token) -> 内容``；具体产出形态由 origin 决定。"""

#: 内置 origin 的解析函数表；Session 的 ``OriginRegistry`` 在构造时把它们包成
#: :class:`~lectora.components.resource.origin.FunctionOrigin` 并拷贝一份。
BUILTIN_ORIGIN_RESOLVERS: dict[str, OriginResolver] = {
    "assets":   _resolve_assets,    # -> Path | value
    "content":  _resolve_content,   # -> Chapter (dict)
    "external": _resolve_external,  # -> str
    "config":   _resolve_config,    # -> JsonFile | value
    "fonts":    _resolve_fonts,     # -> list[FontFace]

    "task":     _resolve_task,      # -> JsonFile | value | Path | str
    "security": _resolve_security,  # -> str | dict | bool
    "contribution": _resolve_contribution,   # -> dict | list[dict]
}


def register_builtin_origins(registry: Any) -> None:
    """把内置 origin 登记进 Session 级注册表（归属 ``builtin``）。"""
    from .origin import FunctionOrigin

    for name, fn in BUILTIN_ORIGIN_RESOLVERS.items():
        registry.register(name, FunctionOrigin(fn, raw_path=True), owner="builtin",
                          replace=True)
