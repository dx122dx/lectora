# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""贡献类别表：``plugin.json`` 的 ``provides`` → 贡献的**唯一**解析与展开路径。

每个类别一行 :class:`KindSpec`，新增一类只需加一行 —— 这是「统一注册模型」
在**声明层**的落点：所有类别走「类别表 + 一条循环」，不各写解析与注册分支。

类别表负责三件事：

1. **声明归一**：简写 ``"pkg.mod:ATTR"`` 与展开式
   ``{"ref": "...", "description": "...", ...}`` 统一成 :class:`ContributionDecl`；
2. **展开**：把「声明 + 插件根 + 命名空间」翻成具体的
   :class:`..plugin.contribution.Contribution`（读文件 / 解析 JSON / 校验载荷
   类型 / 构造 ``Identifier`` / 按需写派生索引）；
3. **白名单**：``overlay_safe`` 标记哪些类别允许出现在本地覆盖层 —— 覆盖层是
   **数据文件**，绝不允许注入可执行引用（只有数据型的 source / format 放行，
   见 ``plugin/overlay.py``）。

依赖方向：本模块依赖运行时模型 ``contribution.py``（类别词汇表在那里定义），
反向不成立；``manifest.py`` 依赖本模块产出声明列表，本模块不依赖它。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Optional

from lectora.components.config import ConfigError
from lectora.components.catalog import (FormatItem, SourceItem,
                                        format_identifier, normalize_formats,
                                        source_from_item)
from lectora.utils.identifier import Identifier
from lectora.utils.json_list import parse_json_list
from lectora.components.module import Module
from lectora.components.module.bundle import BundleManifest
from lectora.components.module.bundle import register as register_bundle
from lectora.typecheck import FreeDict
from lectora.components.resource.origin import Origin, validate_resource_name
from .contribution import (KIND_BUNDLE, KIND_COMMAND, KIND_FORMAT, KIND_MODULE,
                           KIND_ORIGIN, KIND_PAGE, KIND_PANEL, KIND_RUNNER,
                           KIND_SCRIPT, KIND_SOURCE, Contribution,
                           source_plugin)
from .ui import page_from_item, panel_from_item
from .script import PluginScript

if TYPE_CHECKING:  # 仅类型：避免与 root 的运行时耦合
    from .root import PluginRoot


@dataclass(frozen=True)
class ContributionDecl:
    """一条**声明**（还没变成贡献）。

    - 引用型（``provider="ref"``）：``id`` 是声明键（bare），``ref`` 是
      ``"pkg.mod:ATTR"``；
    - 文件型（``provider="file"``）：``rel`` 是相对插件根的文件路径；真正的
      标识要读过文件才知道（一个文件可展开成多条贡献）。

    ``name`` / ``description`` 是**声明自带**的人读名与说明（都可选，覆盖载荷
    自身的同名项）—— 三件套里 ``id`` 是标识，``name`` 只供人读，不许互换；
    ``extra`` 收声明里的其它键，按类别解读（如脚本的 ``usage``）。
    """

    kind: str
    #: 标识（声明键 / bare）；文件型留空 —— 要读过文件才知道
    id: str = ""
    #: **供人读取**的名字（可选；展示层缺省回落 ``id``）
    name: str = ""
    ref: str = ""
    rel: str = ""
    description: str = ""
    #: 声明里除已知键之外的附加注记
    extra: FreeDict = field(default_factory=dict)

    @property
    def label(self) -> str:
        """显示用标识：引用型给 bare 名，文件型给相对路径。"""
        return self.id or self.rel


@dataclass(frozen=True)
class KindSpec:
    """一个类别的声明解析与展开规则。

    ``key``（``provides`` 块里的键，复数）与 ``kind``（贡献类别，单数）**刻意
    分开**：前者是作者书写的声明字段名，后者是登记表里的类别名 —— 两者不一致
    时（``sources`` vs ``source``）必须显式表达，不能靠猜。
    """

    key: str                 # provides 块里的键，如 "modules"
    kind: str                # 贡献类别，如 KIND_MODULE（"module"）
    provider: str            # "ref"（一项一码）| "file"（一文件多条）
    singular: str            # 人读名词（报错与列表标题用）
    expand: Callable[[ContributionDecl, "PluginRoot", str],
                     list[Contribution]]
    overlay_safe: bool = False      # 是否允许出现在本地覆盖层（数据型才放行）
    #: 单条条目的已知键契约（``SourceItem`` / ``FormatItem``）；引用型类别没有
    #: 数据载荷，留 ``None``。文件声明与覆盖层内联条目共用这一份。
    item_schema: Any = None


# --------------------------------------------------------------------------- #
# 展开：声明 → 贡献
# --------------------------------------------------------------------------- #

def _load_attr(root: "PluginRoot", ref: str, label: str, what: str) -> Any:
    """解析 ``'pkg.mod:ATTR'`` 引用取属性（``ATTR`` 缺省 ``MODULE``）。"""
    dotted, _, attr = ref.partition(":")
    attr = attr or "MODULE"
    try:
        mod = root.import_module(dotted)
    except Exception as e:
        raise RuntimeError(f"{what} {label}：import {dotted!r} 失败：{e}") from e
    try:
        return getattr(mod, attr)
    except AttributeError as e:
        raise RuntimeError(
            f"{what} {label}：{ref} 中未找到属性 {attr}") from e


def _expand_module(decl: ContributionDecl, root: "PluginRoot",
                   ns: str) -> list[Contribution]:
    obj = _load_attr(root, decl.ref, decl.id, "模块")
    if not isinstance(obj, Module):
        raise RuntimeError(
            f"模块 {decl.id}：{decl.ref} 不是 Module 实例"
            f"（实际 {type(obj).__name__}）")
    if obj.manifest.id != decl.id:
        raise RuntimeError(
            f"模块注册名 {decl.id!r} 与 ModuleManifest.id "
            f"{obj.manifest.id!r} 不一致")
    obj.manifest.namespace = ns
    return [Contribution(
        kind=decl.kind, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name or obj.manifest.name,     # 声明优先，其次载荷自带
        description=decl.description or obj.manifest.description,
        source=source_plugin(ns))]


def _expand_bundle(decl: ContributionDecl, root: "PluginRoot",
                   ns: str) -> list[Contribution]:
    obj = _load_attr(root, decl.ref, decl.id, "bundle")
    if not isinstance(obj, BundleManifest):
        raise RuntimeError(
            f"bundle {decl.id}：{decl.ref} 不是 BundleManifest 实例"
            f"（实际 {type(obj).__name__}）")
    if obj.kind != decl.id:
        raise RuntimeError(
            f"bundle 注册名 {decl.id!r} 与 BundleManifest.kind "
            f"{obj.kind!r} 不一致")
    # core 层全局表是**派生索引**：真值在贡献登记表，这里同步一份，
    # 让「运行时按 kind 查 schema」的既有路径零改动。
    register_bundle(obj, namespace=ns)
    return [Contribution(
        kind=decl.kind, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name,                          # bundle 载荷没有人读名
        description=decl.description or obj.description,
        source=source_plugin(ns))]


def _read_list(root: "PluginRoot", decl: ContributionDecl, *,
               what: str,
               list_fields: Iterable[str] = ()) -> list[FreeDict]:
    """读声明指向的 JSON 列表文件（失败信息带类别名，便于定位）。"""
    try:
        text = root.read_text(decl.rel)
    except (OSError, ValueError, KeyError) as e:
        raise RuntimeError(f"读取 {what} 文件 {decl.rel} 失败：{e}") from e
    return parse_json_list(decl.rel, text, list_fields=list_fields)


def items_to_contributions(kind: str, items: list[FreeDict], ns: str, *,
                           source: str) -> list[Contribution]:
    """**内联条目** → 贡献：数据型类别的唯一换算实现。

    两条路共用这一处，避免换算逻辑分叉：

    - 声明型（``plugin.json`` 的 ``sources`` / ``formats``）：条目来自声明
      指向的**文件**；
    - 覆盖层（``contributions.json``）：条目**内联**在 JSON 里。

    身份一律取自条目自身（``name`` 可写 ``ns:bare``，裸名按 ``ns`` 补齐）。
    """
    if kind == KIND_SOURCE:
        out: list[Contribution] = []
        for item in items:
            info = source_from_item(item, namespace=ns)
            # 身份是 id；人读名 entry 的 name 原样带过（可空）
            out.append(Contribution(
                kind=kind, ident=Identifier(info.namespace, info.id),
                data=info, name=info.name, description=info.description,
                source=source))
        return out
    if kind == KIND_FORMAT:
        # 插件格式的 id 归一成 ns:bare（裸名 = 本插件命名空间）
        return [Contribution(
            kind=kind, ident=format_identifier(fmt), data=fmt,
            name=str(fmt.get("name") or "").strip(),
            description=str(fmt.get("description") or ""), source=source)
            for fmt in normalize_formats(items, namespace=ns)]
    raise RuntimeError(f"类别 {kind!r} 不支持内联条目")


def _expand_source(decl: ContributionDecl, root: "PluginRoot",
                   ns: str) -> list[Contribution]:
    return items_to_contributions(
        decl.kind, _read_list(root, decl, what="数据源"), ns,
        source=source_plugin(ns))


def _expand_format(decl: ContributionDecl, root: "PluginRoot",
                   ns: str) -> list[Contribution]:
    return items_to_contributions(
        decl.kind,
        _read_list(root, decl, what="导出格式", list_fields=("pipeline",)), ns,
        source=source_plugin(ns))


def _expand_script(decl: ContributionDecl, root: "PluginRoot",
                   ns: str) -> list[Contribution]:
    """脚本：校验载荷，并允许**声明**覆盖 / 补充展示信息与所需权限。

    ``ScriptManifest`` 是 Python 侧的缺省值，``plugin.json`` 的声明优先 ——
    ``usage`` / ``uri_permissions`` 这类"给人看的、给鉴权用的"信息写在声明里更
    合适（不必为了改一句用法说明而改代码）。
    """
    obj = _load_attr(root, decl.ref, decl.id, "脚本")
    if not isinstance(obj, PluginScript):
        raise RuntimeError(
            f"脚本 {decl.id}：{decl.ref} 不是 PluginScript 实例"
            f"（实际 {type(obj).__name__}）")
    if obj.manifest.id != decl.id:
        raise RuntimeError(
            f"脚本注册名 {decl.id!r} 与 ScriptManifest.id "
            f"{obj.manifest.id!r} 不一致")

    if decl.name:
        obj.manifest.name = decl.name
    if decl.description:
        obj.manifest.description = decl.description
    usage = str(decl.extra.get("usage") or "")
    if usage:
        obj.manifest.usage = usage
    perms = decl.extra.get("uri_permissions")
    if perms is not None:
        if not isinstance(perms, list):
            raise ConfigError(
                f"scripts.{decl.id} 的 uri_permissions 必须是数组：{perms!r}")
        obj.manifest.uri_permissions = tuple(
            str(x).strip() for x in perms if str(x).strip())

    return [Contribution(
        kind=decl.kind, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name or obj.manifest.name,     # 声明优先，其次脚本自带
        description=decl.description or obj.manifest.description,
        source=source_plugin(ns))]


_COMMAND_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")


def _expand_command(decl: ContributionDecl, root: "PluginRoot",
                    ns: str) -> list[Contribution]:
    """CLI 命令：manifest 负责可发现元数据，载荷是实现 ``add_arguments`` /
    ``run`` 的 ``CommandNodeBase`` 子类。"""
    obj = _load_attr(root, decl.ref, decl.id, "命令")
    if not isinstance(obj, type):
        raise RuntimeError(
            f"命令 {decl.id}：{decl.ref} 不是命令类（实际 {type(obj).__name__}）")
    for method in ("add_arguments", "run"):
        if not callable(getattr(obj, method, None)):
            raise RuntimeError(f"命令 {decl.id} 的处理类缺少 {method}()")
    declared_name = str(getattr(obj, "name", "") or "")
    if declared_name and declared_name != decl.id:
        raise RuntimeError(
            f"命令 {decl.id!r} 与处理类 name {declared_name!r} 不一致")
    return [Contribution(
        kind=decl.kind, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name, description=decl.description,
        source=source_plugin(ns))]


def _expand_origin(decl: ContributionDecl, root: "PluginRoot",
                   ns: str) -> list[Contribution]:
    obj = _load_attr(root, decl.ref, decl.id, "origin")
    if not isinstance(obj, Origin):
        raise RuntimeError(
            f"origin {decl.id}：{decl.ref} 不是 Origin 实例"
            f"（实际 {type(obj).__name__}）")
    return [Contribution(
        kind=decl.kind, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name, description=decl.description, source=source_plugin(ns))]


def _expand_runner(decl: ContributionDecl, root: "PluginRoot",
                   ns: str) -> list[Contribution]:
    obj = _load_attr(root, decl.ref, decl.id, "runner")
    if not callable(getattr(obj, "run", None)):
        raise RuntimeError(f"runner {decl.id}：{decl.ref} 缺少 run() 方法")
    origins = [str(x).strip() for x in (decl.extra.get("origins") or [])]
    return [Contribution(
        kind=decl.kind, ident=Identifier(ns, decl.id), data=obj,
        name=decl.name, description=decl.description,
        source=source_plugin(ns), extra={"origins": origins})]


def _expand_page(decl: ContributionDecl, root: "PluginRoot",
                 ns: str) -> list[Contribution]:
    items = _read_list(root, decl, what="页面",
                       list_fields=("permissions",))
    out: list[Contribution] = []
    for i, item in enumerate(items, start=1):
        where = f"pages.{decl.rel}#{i}"
        try:
            spec = page_from_item(item, where=where)
            ident = Identifier(ns, spec.id)
        except ValueError as e:
            raise ConfigError(f"{where}：{e}") from e
        out.append(Contribution(
            kind=decl.kind, ident=ident, data=spec,
            name=spec.title, description=spec.description,
            source=source_plugin(ns)))
    return out


def _expand_panel(decl: ContributionDecl, root: "PluginRoot",
                  ns: str) -> list[Contribution]:
    items = _read_list(root, decl, what="面板",
                       list_fields=("permissions", "blocks"))
    out: list[Contribution] = []
    for i, item in enumerate(items, start=1):
        where = f"panels.{decl.rel}#{i}"
        try:
            spec = panel_from_item(item, where=where)
            ident = Identifier(ns, spec.id)
        except ValueError as e:
            raise ConfigError(f"{where}：{e}") from e
        out.append(Contribution(
            kind=decl.kind, ident=ident, data=spec,
            name=spec.title, description=spec.description,
            source=source_plugin(ns)))
    return out


#: 类别表：新增类别只需加一行（解析、展开、白名单、显示名一并就位）。
_SPECS: tuple[KindSpec, ...] = (
    KindSpec(key="modules", kind=KIND_MODULE, provider="ref",
             singular="模块", expand=_expand_module),
    KindSpec(key="bundles", kind=KIND_BUNDLE, provider="ref",
             singular="bundle", expand=_expand_bundle),
    KindSpec(key="sources", kind=KIND_SOURCE, provider="file",
             singular="数据源", expand=_expand_source, overlay_safe=True,
             item_schema=SourceItem),
    KindSpec(key="formats", kind=KIND_FORMAT, provider="file",
             singular="导出格式", expand=_expand_format, overlay_safe=True,
             item_schema=FormatItem),
    KindSpec(key="scripts", kind=KIND_SCRIPT, provider="ref",
             singular="脚本", expand=_expand_script),
    KindSpec(key="commands", kind=KIND_COMMAND, provider="ref",
             singular="命令", expand=_expand_command),
    KindSpec(key="origins", kind=KIND_ORIGIN, provider="ref",
             singular="origin", expand=_expand_origin),
    KindSpec(key="runners", kind=KIND_RUNNER, provider="ref",
             singular="runner", expand=_expand_runner),
    KindSpec(key="pages", kind=KIND_PAGE, provider="file",
             singular="页面", expand=_expand_page),
    KindSpec(key="panels", kind=KIND_PANEL, provider="file",
             singular="面板", expand=_expand_panel),
)

#: 贡献类别（单数）→ spec：登记 / 展开侧用。
KIND_SPECS: dict[str, KindSpec] = {s.kind: s for s in _SPECS}

#: ``provides`` 块里的键（复数）→ spec：声明解析侧用。
KIND_SPECS_BY_KEY: dict[str, KindSpec] = {s.key: s for s in _SPECS}


def overlay_keys() -> tuple[str, ...]:
    """允许出现在本地覆盖层的**声明键**（只有数据型类别放行）。"""
    return tuple(s.key for s in KIND_SPECS.values() if s.overlay_safe)


# --------------------------------------------------------------------------- #
# 声明解析
# --------------------------------------------------------------------------- #

def parse_provides(provides: Any, *, where: str) -> list[ContributionDecl]:
    """``provides`` 块 → 声明列表（类别表驱动；未知类别报错）。

    ``None`` / 缺省 → 空列表（最小插件只声明元数据是合法的）。
    """
    if provides is None:
        return []
    if not isinstance(provides, dict):
        raise ConfigError(f"{where} 必须是对象（类别 → 声明）：{provides!r}")
    out: list[ContributionDecl] = []
    for key, value in provides.items():
        spec = KIND_SPECS_BY_KEY.get(str(key))
        if spec is None:
            raise ConfigError(
                f"{where} 里有未知类别 {key!r}"
                f"（可用：{'、'.join(sorted(KIND_SPECS_BY_KEY))}）")
        out.extend(_parse_kind(spec, value, where=f"{where}.{key}"))
    return out


def _parse_kind(spec: KindSpec, value: Any, *,
                where: str) -> list[ContributionDecl]:
    if spec.provider == "ref":
        if not isinstance(value, dict):
            raise ConfigError(f"{where} 必须是对象（标识 → 引用）：{value!r}")
        decls = [_ref_decl(spec, str(name), raw, where=f"{where}.{name}")
                 for name, raw in value.items()]
        if spec.kind == KIND_COMMAND:
            for d in decls:
                if not _COMMAND_NAME_RE.fullmatch(d.id):
                    raise ConfigError(
                        f"{where} 的命令名非法：{d.id!r}（小写字母开头，仅字母、"
                        f"数字、_、-）")
                if not str(d.extra.get("help") or "").strip():
                    raise ConfigError(f"{where}.{d.id} 缺少 help")
        elif spec.kind in (KIND_ORIGIN, KIND_RUNNER):
            for d in decls:
                try:
                    validate_resource_name(
                        d.id, what="origin" if spec.kind == KIND_ORIGIN
                        else "runner")
                except ValueError as e:
                    raise ConfigError(f"{where}.{d.id}：{e}") from e
                if spec.kind == KIND_RUNNER:
                    origins = d.extra.get("origins")
                    if not isinstance(origins, list) or not origins:
                        raise ConfigError(
                            f"{where}.{d.id} 必须声明非空的 origins 数组")
                    for origin in origins:
                        try:
                            validate_resource_name(str(origin), what="origin")
                        except ValueError as e:
                            raise ConfigError(
                                f"{where}.{d.id} 的 origins 非法：{e}") from e
        return decls
    if not isinstance(value, list):
        raise ConfigError(f"{where} 必须是数组（文件相对路径）：{value!r}")
    out: list[ContributionDecl] = []
    for raw in value:
        rel = str(raw or "").strip()
        if not rel:
            continue
        if ".." in rel or rel.startswith(("/", "\\")):
            raise ConfigError(f"{where} 不允许包含 .. 或绝对路径：{rel!r}")
        out.append(ContributionDecl(kind=spec.kind, rel=rel))
    return out


def _ref_decl(spec: KindSpec, name: str, raw: Any, *,
              where: str) -> ContributionDecl:
    """引用型声明：简写 ``"pkg.mod:ATTR"`` 或展开式 ``{"ref": ..., ...}``。"""
    if isinstance(raw, str):
        ref, extra = raw.strip(), {}
    elif isinstance(raw, dict):
        ref = str(raw.get("ref") or "").strip()
        extra = {str(k): v for k, v in raw.items() if k != "ref"}
    else:
        raise ConfigError(f"{where} 应为引用字符串或对象：{raw!r}")
    if ":" not in ref:
        raise ConfigError(
            f"{where} 应为 'pkg.mod:ATTR' 格式，得到 {ref!r}")
    return ContributionDecl(
        kind=spec.kind, id=name, ref=ref,
        name=str(extra.get("name") or "").strip(),
        description=str(extra.get("description") or ""), extra=extra)


def summarize(declarations: Iterable[ContributionDecl]
              ) -> list[tuple[str, list[str]]]:
    """声明清单 → ``[(人读类别名, [标识 / 文件相对路径, ...]), ...]``。

    按声明顺序聚合（同一类别只出现一次）—— 供 ``plugins info`` 与信任提示
    显示「这个插件声明了什么」，不管是哪一类都不必再改调用方。
    """
    out: dict[str, list[str]] = {}
    for decl in declarations:
        spec = KIND_SPECS.get(decl.kind)
        label = spec.singular if spec is not None else decl.kind
        out.setdefault(label, []).append(decl.label)
    return list(out.items())


__all__ = ["ContributionDecl", "KindSpec", "KIND_SPECS",
           "KIND_SPECS_BY_KEY", "parse_provides", "summarize",
           "items_to_contributions", "overlay_keys"]
