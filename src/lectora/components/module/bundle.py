# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Pipeline 数据契约与 bundle kind 注册表。

- ``Bundle`` / ``BundleGroup``：pipeline 数据载体（单个 / 成组）
- ``ExportItem``：单个待写产物（``builtin:exportable`` 的载荷）
- ``BundleManifest`` / ``register`` / ``validate``：bundle kind 注册表

**Bundle kind 注册表**：

    builtin:update-request   source pipeline 起点哨兵
    builtin:path             单条 URL / 路径记录（data: dict | str）
    builtin:directory        受管临时目录（data: Path）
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
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Generic, Iterator, Optional, cast

from typing_extensions import TypeVar, TypedDict

from lectora.components.content.model import Chapter
from lectora.utils.console import get_logger
from lectora.utils.identifier import (BUILTIN_NAMESPACE, Identifier, IdentifierError,
                               resolve)
from lectora.utils.registry_domain import RegistryDomain

_log = get_logger("module.bundle")


# =========================================================================== #
# Bundle
# =========================================================================== #

#: 载体载荷的类型参数。缺省 ``Any``：裸写 ``Bundle`` 等价 ``Bundle[Any]``。
_DataT = TypeVar("_DataT", default=Any)
#: 注记的类型参数。缺省 ``Mapping[str, Any]``：开放形态，未知键保留。
_MetaT = TypeVar("_MetaT", default=Mapping[str, Any])


class KindedMeta(TypedDict, total=False):
    """``meta`` 中被 pipeline 读取的唯一键；其余键由各 kind / 模块自定。

    只作「已知键宽容」校验与静态窄化的契约，不重建 meta，未知键原样保留。
    """

    kind: str


@dataclass(slots=True)
class Bundle(Generic[_DataT, _MetaT]):
    """pipeline 数据载体，永远只承载**一个**实体。

    ``data`` 承载载荷：
        - ``directory`` kind：受管临时目录（``Path``）
        - ``path`` / ``chapter`` / ``placeholder-meta`` / ``exportable``：单条
        - ``update-request`` / ``done``：None

    需要表达多个元素时用 :class:`BundleGroup`（每项一个 ``Bundle``），
    ``data`` 不再允许是 list。

    参数化（``Bundle[Chapter]``）只做静态收窄：``slots=True`` 下不会写入
    ``__orig_class__``，运行期拿不到类型参数，形状仍靠
    :mod:`lectora.components.pipeline.guards` 的装饰器与业务判断。

    生命周期：``cleanup()`` 由 ``pipeline.steps.run_steps`` 在"上一步产出被
    新 Bundle 取代"时调用（见 ``_dispose_prev``）。
    """

    data: _DataT = cast(_DataT, None)
    # 开放形态：未知键保留
    meta: _MetaT = field(default_factory=lambda: cast(_MetaT, {}))

    def cleanup(self) -> None:
        """删除 ``data`` 指向的临时目录（仅当它是存在的目录）。

        幂等：重复调用安全；非目录 data（list / None 等）不动。
        """
        data = self.data
        if isinstance(data, Path):
            try:
                if data.exists() and data.is_dir():
                    shutil.rmtree(data, ignore_errors=True)
            except OSError:
                pass
            self.data = cast(_DataT, None)


@dataclass(slots=True)
class BundleGroup(Generic[_DataT, _MetaT]):
    """复数载体：一组同 kind 的 Bundle，每项承载一个实体。

    用专门类型而不是 ``list[Bundle]``：模块顺手返回的列表不应被误当成
    一组分支。组是唯一的复数形态——``Bundle.data`` 不再容纳 list。

    ``meta`` 承载**批级**注记（导出 ``targets``、完整目录、计数）；只属于
    某一项的注记留在该项 ``Bundle.meta``。组级 meta 与项级 meta 各自独立
    参数化：``BundleGroup[Chapter, GroupMeta]`` 不约束 ``items`` 的 meta。
    """

    items: list[Bundle[_DataT, Any]] = field(default_factory=list)
    # 开放形态：未知键保留
    meta: _MetaT = field(default_factory=lambda: cast(_MetaT, {}))

    def __iter__(self) -> Iterator[Bundle[_DataT, Any]]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, index: int) -> Bundle[_DataT, Any]:
        return self.items[index]

    def cleanup(self) -> None:
        """回收组内各 Bundle 的临时目录（幂等）。"""
        for b in self.items:
            b.cleanup()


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

_DOMAIN: RegistryDomain[BundleManifest] = RegistryDomain("bundle")


def _tables() -> dict[str, dict[str, BundleManifest]]:
    return _DOMAIN.table()


def register(manifest: BundleManifest, *,
             namespace: str = BUILTIN_NAMESPACE,
             override: bool = False) -> None:
    """登记 bundle kind。

    冲突口径与内置表一致：内置重复注册需 ``override=True``，插件撞内置一律报错；
    插件之间同 kind 后写覆盖（加载顺序即优先级）。
    """
    _log.debug("register kind=%s ns=%s override=%s",
               manifest.kind, namespace, override)
    if namespace == BUILTIN_NAMESPACE:
        if _DOMAIN.has(Identifier.builtin(manifest.kind)) and not override:
            raise ValueError(f"内置 bundle kind 已存在: {manifest.kind}")
        manifest.namespace = BUILTIN_NAMESPACE
        _DOMAIN.register(Identifier.builtin(manifest.kind), manifest)
        return
    if _DOMAIN.has(Identifier.builtin(manifest.kind)):
        raise ValueError(
            f"插件 bundle kind {manifest.kind!r} 与内置冲突；请换个名字")
    manifest.namespace = namespace
    _DOMAIN.register(Identifier(namespace, manifest.kind), manifest)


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
    return {m.qualified_name: m for _, m in _DOMAIN.items()}


def clear_plugins() -> None:
    for ns in list(_DOMAIN.table()):
        if ns != BUILTIN_NAMESPACE:
            _DOMAIN.clear(ns)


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
    if isinstance(data, (str, Path)):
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
        description="受管临时目录（data: Path）",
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
    "Bundle", "BundleGroup", "ExportItem", "KindedMeta",
    # bundle kind
    "BundleManifest",
    "register", "get", "validate", "describe", "all_manifests",
    "clear_plugins",
    "BUILTIN_UPDATE_REQUEST", "BUILTIN_PATH", "BUILTIN_DIRECTORY",
    "BUILTIN_CHAPTER", "BUILTIN_PLACEHOLDER_META", "BUILTIN_EXPORTABLE",
    "BUILTIN_DONE", "SYSTEM_KINDS",
]
