# -*- coding: utf-8 -*-
"""核心契约与类型注册表（"数据契约 + 类型登记"）。

- ``Bundle`` / ``BundleGroup``：pipeline 数据载体
- ``Chapter`` / ``Node`` / ``ExportItem``：内容模型
- ``PlaceholderRunner``：VFS 检测到 pipeline 字段时调用的执行器协议
- ``BundleManifest`` / ``register`` / ``validate``：bundle kind 注册表

**Bundle kind 注册表**：

    builtin:update-request   source pipeline 起点哨兵
    builtin:path             单条 URL / 路径记录（data: dict | str）
    builtin:directory        受管临时目录（data: PathJail | Path）
    builtin:chapter          单章（data: Chapter）
    builtin:placeholder-meta 单条占位符输入（data: {pipeline, param, chapter}）
    builtin:exportable       单个待写产物（data: ExportItem）
    builtin:done             pipeline 终点哨兵

约定：
    - 所有 io 声明里的 kind 均为 qualified（``ns:kind``）
    - 模块注册时裸 kind 会被 ``ModuleManifest.bind_namespace`` 补全
    - 未注册的 kind 视为"无 schema"，校验跳过（非强制）
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import (Any, Callable, Generic, Iterator, NotRequired, Optional,
                    Protocol, TypedDict, cast)

from typing_extensions import TypeVar

from .console import get_logger
from .frontmatter import parse_front_matter, strip_front_matter
from .identifier import BUILTIN_NAMESPACE, Identifier, IdentifierError, resolve
from .pathjail import PathJail, real_path

_log = get_logger("core.types")


# =========================================================================== #
# Bundle
# =========================================================================== #

#: 载体载荷的类型参数。缺省 ``Any``：裸写 ``Bundle`` 等价 ``Bundle[Any]``，
#: 既有注解无需改动。
_DataT = TypeVar("_DataT", default=Any)


@dataclass(slots=True)
class Bundle(Generic[_DataT]):
    """pipeline 数据载体，永远只承载**一个**实体。

    ``data`` 承载载荷：
        - ``directory`` kind：受管临时目录（``PathJail``）
        - ``path`` / ``chapter`` / ``placeholder-meta`` / ``exportable``：单条
        - ``update-request`` / ``done``：None

    需要表达多个元素时用 :class:`BundleGroup`（每项一个 ``Bundle``），
    ``data`` 不再允许是 list。

    参数化（``Bundle[Chapter]``）只做静态收窄：``slots=True`` 下不会写入
    ``__orig_class__``，运行期拿不到类型参数，形状仍靠
    :mod:`src.pipeline.guards` 的装饰器与业务判断。

    生命周期：``cleanup()`` 由 ``source.updater.run_steps`` 在"上一步产出被
    新 Bundle 取代"时调用（见 ``_dispose_prev``）。
    """

    data: _DataT = cast(_DataT, None)
    # 开放形态：见 :class:`BundleMeta`（已知键契约，未知键保留）
    meta: dict[str, Any] = field(default_factory=dict)

    def cleanup(self) -> None:
        """删除 ``data`` 指向的临时目录（仅当它是存在的目录）。

        幂等：重复调用安全；非目录 data（list / None 等）不动。
        """
        data = self.data
        if isinstance(data, PathJail):
            try:
                data = real_path(data)
            except RuntimeError:                  # 对象已失效：无可清理
                self.data = cast(_DataT, None)
                return
        if isinstance(data, Path):
            try:
                if data.exists() and data.is_dir():
                    shutil.rmtree(data, ignore_errors=True)
            except OSError:
                pass
            self.data = cast(_DataT, None)


@dataclass(slots=True)
class BundleGroup(Generic[_DataT]):
    """复数载体：一组同 kind 的 Bundle，每项承载一个实体。

    用专门类型而不是 ``list[Bundle]``：模块顺手返回的列表不应被误当成
    一组分支。组是唯一的复数形态——``Bundle.data`` 不再容纳 list。

    ``meta`` 承载**批级**注记（导出 ``targets``、完整目录、计数）；只属于
    某一项的注记留在该项 ``Bundle.meta``。
    """

    items: list[Bundle[_DataT]] = field(default_factory=list)
    # 开放形态：见 :class:`BundleMeta`（已知键契约，未知键保留）
    meta: dict[str, Any] = field(default_factory=dict)

    def __iter__(self) -> Iterator[Bundle[_DataT]]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, index: int) -> Bundle[_DataT]:
        return self.items[index]

    def cleanup(self) -> None:
        """回收组内各 Bundle 的临时目录（幂等）。"""
        for b in self.items:
            b.cleanup()


# =========================================================================== #
# 开放形态契约（TypedDict 仅作文档 + 已知键校验，字段仍存 dict[str, Any]）
# =========================================================================== #
#
# ``Bundle.meta`` / ``Chapter.meta`` / ``Node.meta`` 是**开放形态**：源码 /
# 插件 / 内容会写入任意键（如 ``filled`` / ``toc`` / ``missing`` / 自定义 front
# matter 字段）。若把它们标成 TypedDict，typeguard 会拒绝未知键（见
# :mod:`src.typecheck` 说明）。故字段保持 ``dict[str, Any]``，下面这些
# TypedDict 只作为契约，用 :func:`src.typecheck.is_meta` 做「已知键宽容」校验。

class ExportTarget(TypedDict, total=False):
    """导出目标（来自目录树勾选 / pipeline 产出）。"""

    path: str                       # 相对库根的内容路径
    kind: str                       # "dir" | "md"
    title: str
    rel: str


class BundleMeta(TypedDict, total=False):
    """``Bundle.meta`` 的已知键契约。

    携带跨步骤传递的元信息：kind（哨兵标识）、计数、来源信息、占位符
    pipeline 的 ``targets`` 等。未知键保留。
    """

    kind: str
    n_md: int
    n_html: int
    n_chapters: int
    n_parts: int
    url: str
    title: str
    wiki_base: str
    errors: list[str]
    pipeline_rel: str
    targets: list[ExportTarget]
    files: list[str]
    # 逐页元数据：键是目录内相对路径（单页为 ""），值是抓取阶段留下的字段。
    # 抓取与转换只隔几步模块调用，随 bundle 传递即可，不必落盘。
    pages: dict[str, dict[str, Any]]


# =========================================================================== #
# Chapter（统一表示）
# =========================================================================== #

@dataclass(slots=True)
class Chapter:
    """章节。

    两种构造方式：

    - VFS / source / export 从原始文本构造：
      ``Chapter.from_raw(rel, raw, is_volume=...)``
    - 手工构造（罕见）：直接给 ``meta`` / ``body`` / ``is_volume``
    """

    rel: str
    # 开放形态：见 :class:`FrontMatter`（已知键契约，未知键保留）
    meta: dict[str, Any] = field(default_factory=dict)
    body: str = ""
    is_volume: bool = False

    raw: str = ""

    title: str = ""
    author: str = ""
    _parsed: bool = False

    @classmethod
    def from_raw(cls, rel: str, raw: str, *,
                 is_volume: bool = False) -> "Chapter":
        ch = cls(rel=rel, raw=raw, is_volume=is_volume)
        ch.parse()
        return ch

    def parse(self) -> "Chapter":
        """从 raw 解析 meta / body / title / author（幂等）。"""
        if self._parsed:
            return self
        if not self.raw:
            self._parsed = True
            return self
        self.meta = parse_front_matter(self.raw)
        self.body = strip_front_matter(self.raw)
        fallback = (self.rel.rsplit("/", 1)[-1] if self.rel else "根目录")
        self.title = str(self.meta.get("title") or fallback)
        self.author = str(self.meta.get("author") or "")
        self._parsed = True
        return self

    def to_raw(self) -> str:
        """还原为 markdown 文本。有 raw 时原样返回；否则从 meta + body 拼。"""
        if self.raw:
            return self.raw
        if not self.meta:
            return self.body
        import yaml
        fm = yaml.safe_dump(self.meta, allow_unicode=True, sort_keys=False,
                            default_flow_style=False).rstrip("\n")
        return f"---\n{fm}\n---\n\n{self.body}"

    @property
    def display_title(self) -> str:
        if self.title:
            return self.title
        fb = (self.rel.rsplit("/", 1)[-1] if self.rel else "根目录")
        return str(self.meta.get("title") or fb)

    @property
    def display_author(self) -> str:
        return self.author or str(self.meta.get("author") or "")


# =========================================================================== #
# Node（VFS.list 的轻量返回）
# =========================================================================== #

@dataclass(slots=True)
class Node:
    """``VFS.list()`` 返回的子节点元信息摘要。"""

    rel: str
    name: str
    title: str
    kind: str                    # "chapter" | "volume"
    # 开放形态：见 :class:`FrontMatter`（已知键契约，未知键保留）
    meta: dict[str, Any] = field(default_factory=dict)
    n: int = 0                   # volume 的后代章节数


# =========================================================================== #
# ExportItem（延迟渲染）
# =========================================================================== #

@dataclass(slots=True)
class ExportItem:
    """一个待写产物。

    - ``filename``：目标文件名（含扩展名）
    - ``write``：``write(target: Path) -> None``；真正落盘
    """

    filename: str
    write: Callable[[Path], None]


# =========================================================================== #
# PlaceholderRunner
# =========================================================================== #

class PlaceholderRunner(Protocol):
    """VFS 检测到章节的 front matter 含 ``pipeline`` 字段时回调。"""

    def __call__(self, chapter: Chapter, work_dir: str) -> None: ...


# =========================================================================== #
# 七个系统哨兵 kind
# =========================================================================== #

BUILTIN_UPDATE_REQUEST = "builtin:update-request"
BUILTIN_PATH           = "builtin:path"
BUILTIN_DIRECTORY      = "builtin:directory"
BUILTIN_CHAPTER        = "builtin:chapter"
BUILTIN_PLACEHOLDER_META = "builtin:placeholder-meta"
BUILTIN_EXPORTABLE     = "builtin:exportable"
BUILTIN_DONE           = "builtin:done"

SYSTEM_KINDS = (
    BUILTIN_UPDATE_REQUEST, BUILTIN_PATH, BUILTIN_DIRECTORY,
    BUILTIN_CHAPTER, BUILTIN_PLACEHOLDER_META, BUILTIN_EXPORTABLE,
    BUILTIN_DONE,
)


# =========================================================================== #
# BundleManifest
# =========================================================================== #

@dataclass
class BundleManifest:
    kind: str
    description: str = ""
    meta_schema: Optional[dict[str, Any]] = None
    validate: Optional[Callable[["Bundle"], list[str]]] = None
    namespace: str = BUILTIN_NAMESPACE

    @property
    def identifier(self) -> Identifier:
        return Identifier(self.namespace, self.kind)

    @property
    def qualified_name(self) -> str:
        return f"{self.namespace}:{self.kind}"


# =========================================================================== #
# 注册表
# =========================================================================== #

_BUILTIN: dict[str, BundleManifest] = {}
_PLUGIN: dict[str, dict[str, BundleManifest]] = {}


def _tables() -> dict[str, dict[str, BundleManifest]]:
    t: dict[str, dict[str, BundleManifest]] = {BUILTIN_NAMESPACE: _BUILTIN}
    t.update(_PLUGIN)
    return t


def register(manifest: BundleManifest, *,
             namespace: str = BUILTIN_NAMESPACE,
             override: bool = False) -> None:
    _log.debug("register kind=%s ns=%s override=%s",
               manifest.kind, namespace, override)
    if namespace == BUILTIN_NAMESPACE:
        if manifest.kind in _BUILTIN and not override:
            raise ValueError(f"内置 bundle kind 已存在: {manifest.kind}")
        manifest.namespace = BUILTIN_NAMESPACE
        _BUILTIN[manifest.kind] = manifest
        return
    if manifest.kind in _BUILTIN:
        raise ValueError(
            f"插件 bundle kind {manifest.kind!r} 与内置冲突；请换个名字")
    manifest.namespace = namespace
    _PLUGIN.setdefault(namespace, {})[manifest.kind] = manifest


def get(kind: str) -> Optional[BundleManifest]:
    try:
        ident = Identifier.parse(kind)
    except ValueError:
        return None
    try:
        return resolve(ident, _tables())
    except IdentifierError:
        return None


def validate(bundle: "Bundle", kind: Optional[str]) -> list[str]:
    if not kind or bundle is None:
        return []
    m = get(kind)
    if m is None or m.validate is None:
        _log.debug("validate kind=%s → 无 schema，跳过", kind)
        return []
    try:
        errs = list(m.validate(bundle)) or []
        if errs:
            _log.debug("validate kind=%s → %d 个错误: %s",
                       kind, len(errs), errs)
        return errs
    except Exception as e:
        _log.debug("validate kind=%s validator 异常: %s", kind, e,
                   exc_info=True)
        return [f"validator 异常: {type(e).__name__}: {e}"]


def describe(kind: Optional[str]) -> str:
    if not kind:
        return "(无)"
    m = get(kind)
    if m is None:
        return f"{kind}（未注册）"
    return f"{m.qualified_name}  {m.description}".rstrip()


def all_manifests() -> dict[str, BundleManifest]:
    out: dict[str, BundleManifest] = {}
    for k, m in _BUILTIN.items():
        out[m.qualified_name] = m
    for ns, table in _PLUGIN.items():
        for k, m in table.items():
            out[m.qualified_name] = m
    return out


def clear_plugins() -> None:
    _PLUGIN.clear()


# =========================================================================== #
# 内置 kind 的 validator
# =========================================================================== #

def _v_update_request(b: "Bundle") -> list[str]:
    errs: list[str] = []
    if b.data is not None:
        errs.append("update-request 的 data 必须为 None")
    return errs


def _v_path(b: "Bundle") -> list[str]:
    errs: list[str] = []
    if not isinstance(b.data, (dict, str)):
        errs.append(
            f"path 的 data 必须是 dict 或 str，实际 {type(b.data).__name__}")
    return errs


def _v_directory(b: "Bundle") -> list[str]:
    errs: list[str] = []
    data = b.data
    if isinstance(data, PathJail):
        if not data.is_dir():
            errs.append("directory 的 data 不是目录")
        return errs
    if isinstance(data, (str, Path)):
        # 插件与宿主都可能自建目录：管线边界统一包装成 PathJail 再下发。
        if not Path(data).is_dir():
            errs.append("directory 的 data 不是目录")
        return errs
    errs.append(f"directory 必须有 data（目录），实际 {type(data).__name__}")
    return errs


def _v_chapter(b: "Bundle") -> list[str]:
    errs: list[str] = []
    if not isinstance(b.data, Chapter):
        errs.append(f"chapter 的 data 必须是 Chapter，实际 {type(b.data).__name__}")
    return errs


def _v_placeholder_meta(b: "Bundle") -> list[str]:
    """校验单条 ``{pipeline, param, chapter}``：三键缺一不可，形状不对即报错。

    只在产出侧跑（``run_steps`` 按上一步的 ``output_kind`` 校验），消费侧
    仍要自己再过一遍 —— 手工构造的 bundle 不经过这里。
    """
    errs: list[str] = []
    item = b.data
    if not isinstance(item, dict):
        return [f"placeholder-meta 的 data 必须是 dict，"
                f"实际 {type(item).__name__}"]
    pipeline = item.get("pipeline")
    if not isinstance(pipeline, list) or not pipeline:
        errs.append("pipeline 必须是非空 list")
    if not isinstance(item.get("chapter"), Chapter):
        errs.append("chapter 必须是 Chapter")
    param = item.get("param")
    if param is not None and not isinstance(param, dict):
        errs.append("param 必须是 dict")
    return errs


def _v_exportable(b: "Bundle") -> list[str]:
    errs: list[str] = []
    if not isinstance(b.data, ExportItem):
        errs.append(
            f"exportable 的 data 必须是 ExportItem，实际 {type(b.data).__name__}")
    return errs


def _v_done(b: "Bundle") -> list[str]:
    errs: list[str] = []
    if b.data is not None:
        errs.append("done 的 data 必须为 None")
    return errs


def _register_sentinels() -> None:
    register(BundleManifest(
        kind="update-request",
        description="source pipeline 起点哨兵（无输入）",
        validate=_v_update_request,
    ))
    register(BundleManifest(
        kind="path",
        description="单条 URL / 路径记录（data: dict | str）",
        validate=_v_path,
    ))
    register(BundleManifest(
        kind="directory",
        description="受管临时目录（data: PathJail）",
        validate=_v_directory,
    ))
    register(BundleManifest(
        kind="chapter",
        description="单章（data: Chapter）",
        validate=_v_chapter,
    ))
    register(BundleManifest(
        kind="placeholder-meta",
        description="单条占位符输入（data: {pipeline, param, chapter}）",
        validate=_v_placeholder_meta,
    ))
    register(BundleManifest(
        kind="exportable",
        description="单个待写产物（data: ExportItem）",
        validate=_v_exportable,
    ))
    register(BundleManifest(
        kind="done",
        description="pipeline 终点哨兵（无输出）",
        validate=_v_done,
    ))


_register_sentinels()


__all__ = [
    # 数据契约
    "Bundle", "BundleGroup", "BundleMeta", "ExportTarget",
    "Chapter", "Node", "ExportItem",
    "PlaceholderRunner",
    # bundle kind
    "BundleManifest",
    "register", "get", "validate", "describe", "all_manifests",
    "clear_plugins",
    "BUILTIN_UPDATE_REQUEST", "BUILTIN_PATH", "BUILTIN_DIRECTORY",
    "BUILTIN_CHAPTER", "BUILTIN_PLACEHOLDER_META", "BUILTIN_EXPORTABLE",
    "BUILTIN_DONE", "SYSTEM_KINDS",
]

#: 沙箱可见：只有数据契约与内置 kind 常量。``register`` / ``clear_plugins``
#: 这类会改全局注册表，插件模块不该碰。
__safe__ = [
    "Bundle", "BundleGroup", "BundleMeta", "ExportTarget",
    "Chapter", "Node", "ExportItem", "PlaceholderRunner", "BundleManifest",
    "BUILTIN_UPDATE_REQUEST", "BUILTIN_PATH", "BUILTIN_DIRECTORY",
    "BUILTIN_CHAPTER", "BUILTIN_PLACEHOLDER_META", "BUILTIN_EXPORTABLE",
    "BUILTIN_DONE", "SYSTEM_KINDS",
]