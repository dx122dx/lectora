# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""plugin.json 解析与校验（``api_version`` 2）。

声明结构（详见 ``docs/config.md``）::

   {
     "id": "sudugu", "name": "速读谷", "version": "2.0.0", "api_version": 2,
     "description": "...", "author": "...",
     "enabled": true, "priority": 100,
     "requires": {"base": ">=1.0,<2"},
     "user_params": ["base_url"],
     "hooks": {"init": "webview.pages:initialize"},
     "provides": {
       "lectora:pipeline.module": {"get-book": "modules.book:GET_BOOK"},
       "lectora:source": ["sources.json"],
       "lectora:script": {"add-book": {"ref": "scripts.add_book:SCRIPT",
                                       "description": "...", "usage": "..."}}
     }
   }

- **``id`` 是命名空间与唯一识别指标**：登记表的 ``Identifier.namespace``、信任表
  键、``data/plugins/<id>/``、assets 命名空间段、脚本 token 前缀全用它。
- **``name`` 只是展示名**（可省，省略时展示回落到 ``id``）—— 两者不互相顶替。
- **目录名只是文件夹名**：目录名与身份是两件事，不校验二者相等。
- **顶层只留元数据**。``user_params`` 是插件配置（``data/plugins/<id>/config.json``）
  的可配置键提示，**不是**贡献项，因此留在顶层；
- **贡献项一律进 ``provides``**（Kind 标识 → 声明）；发现阶段保留原始内容，
  加载阶段按已注册 Kind 校验并展开；
- **``hooks`` 是封闭的挂钩对象**：当前只允许 ``init``，值为无参调用引用；
- 旧顶层字段（``modules`` / ``bundles`` / ``sources`` / ``export_configs``）
  **明确报错**并给出迁移写法；
- 本模块只做「读 JSON + 元数据/形状校验」，**不 import 插件代码**
  （``plugin.view`` 的「只读发现」性质由此保持）。
"""
from __future__ import annotations

import json
import platform
from dataclasses import dataclass, field
from typing import Any, NotRequired, TypedDict

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from lectora.typecheck import FreeDict

from lectora.components.config import ConfigError
from lectora.utils.identifier import Identifier
from lectora.utils.json import read_text_smart
from lectora.utils.paths import has_dotdot
from .root import PluginRoot

#: 支持的声明结构版本。不保留旧版兼容分支：旧字段会明确报错并给出迁移写法。
SUPPORTED_API_VERSIONS = (2,)

#: 已移入 ``provides`` 的顶层字段（出现即报错，不做静默兼容）。
_LEGACY_CONTRIB_FIELDS = ("modules", "bundles", "sources", "export_configs")

#: 允许出现在 ``hooks`` 里的固定挂钩名（封闭名单）。
_KNOWN_HOOKS: tuple[str, ...] = ("init",)


class HooksRaw(TypedDict, total=False):
    """``plugin.json`` 的 ``hooks`` 块：固定挂钩名 → 引用字符串。"""

    init: str


class PluginManifestRaw(TypedDict):
    """plugin.json 的已知键契约（未知键放行；详见 :class:`PluginManifest`）。"""

    #: 命名空间 / 唯一识别指标（必填）
    id: str
    version: str
    api_version: int
    #: 展示名（可省；缺省展示回落到 id）
    name: NotRequired[str]
    description: NotRequired[str]
    author: NotRequired[str]
    python: NotRequired[str]
    enabled: NotRequired[bool]
    priority: NotRequired[int]
    #: 插件间硬依赖：被依赖插件 id → 版本约束（空串 / ``*`` 表示不限版本）。
    requires: NotRequired[dict[str, str]]
    #: Kind 标识 → 原始声明（加载阶段按已注册 Kind 解析）。
    provides: NotRequired[FreeDict]
    #: 固定生命周期挂钩。
    hooks: NotRequired[HooksRaw]
    user_params: NotRequired[list[str]]


@dataclass
class PluginManifest:
    #: 命名空间 / 唯一识别指标（登记、信任、数据目录、token 前缀都用它）。
    id: str
    version: str
    api_version: int = SUPPORTED_API_VERSIONS[0]
    #: 展示名（可空 —— 空时**展示层**回落到 id，数据层不拿 id 冒充 name）。
    name: str = ""
    description: str = ""
    author: str = ""
    python: str = ""
    enabled: bool = True
    priority: int = 100
    #: 插件间硬依赖：被依赖插件 id → 版本约束（空串 / ``*`` 表示不限版本）。
    requires: dict[str, str] = field(default_factory=dict)
    #: 原始 ``provides`` 块（发现阶段不按 Kind 解析）。
    provides: FreeDict = field(default_factory=dict)
    #: 固定生命周期挂钩名 → 引用。
    hooks: dict[str, str] = field(default_factory=dict)
    #: 可配置键的建议值（可选声明；``plugins config set`` 用它做提示，不硬校验）。
    user_params: list[str] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        """展示名：``name`` 缺省时回落到 ``id``（**仅供展示**）。"""
        return self.name or self.id


def parse_manifest(root: PluginRoot) -> PluginManifest:
    if not root.is_file("plugin.json"):
        raise ConfigError(f"{root.display_path()}/plugin.json 不存在")

    try:
        data = root.read_bytes("plugin.json")
    except OSError as e:
        raise ConfigError(f"无法读取 plugin.json: {e}") from e
    try:
        text = read_text_smart("plugin.json", data)
    except ValueError as e:
        raise ConfigError(f"plugin.json 无法解码：{e}") from e

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"plugin.json 不是合法的 JSON：{e.msg}"
            f"（第 {e.lineno} 行第 {e.colno} 列）"
        ) from e
    if not isinstance(raw, dict):
        raise ConfigError(
            f"plugin.json 顶层必须是对象，实际是 {type(raw).__name__}")

    # 已知键宽容校验（未知键放行；失败只记录、不改数据）
    from lectora.typecheck import check_meta
    check_meta(raw, PluginManifestRaw, where="plugin.json")

    # ---- 必填字段 ---- #
    # id 是命名空间与唯一识别指标：形态借 Identifier 的保留字校验（不新增命名规则）
    ident_raw = str(raw.get("id") or "").strip()
    if not ident_raw:
        if raw.get("name"):
            raise ConfigError(
                "plugin.json 缺少 id（id 是命名空间与唯一识别指标；"
                "name 只是展示名，不能代替 id）")
        raise ConfigError("plugin.json 缺少 id")
    try:
        # 借 Identifier.parse 的保留字校验（不新增命名规则）；路径分隔符与
        # ``..`` 另挡 —— 它们不是保留字，但 id 会变成 plugins/<id> 与
        # data/plugins/<id>/ 这样的**目录名**。
        Identifier.parse(f"{ident_raw}:x")
        if "/" in ident_raw or has_dotdot(ident_raw):
            raise ValueError("不能包含路径分隔符或 ..")
    except ValueError as e:
        raise ConfigError(f"plugin.json 的 id 非法：{ident_raw!r}（{e}）") from e

    name = str(raw.get("name") or "").strip()   # 展示名，可省

    version = str(raw.get("version") or "").strip()
    if not version:
        raise ConfigError("plugin.json 缺少 version")

    # ---- 旧字段：明确报错 + 迁移写法 ---- #
    legacy = [k for k in _LEGACY_CONTRIB_FIELDS if k in raw]
    if legacy:
        fields = "、".join(repr(k) for k in legacy)
        raise ConfigError(
            f"plugin.json 不再支持顶层字段 {fields}（api_version 2 起移入 "
            f"provides 块）：请改写成 \"provides\": "
            f"{{\"{legacy[0]}\": …}}；迁移说明见 docs/config.md")

    api_version = raw.get("api_version")
    if not isinstance(api_version, int) or isinstance(api_version, bool):
        raise ConfigError("plugin.json 缺少 api_version（整数）")
    if api_version not in SUPPORTED_API_VERSIONS:
        raise ConfigError(
            f"api_version={api_version} 不受支持"
            f"（支持：{', '.join(map(str, SUPPORTED_API_VERSIONS))}）")

    # ---- Python 版本约束（可选） ---- #
    python_spec = str(raw.get("python") or "").strip()
    if python_spec:
        try:
            spec = SpecifierSet(python_spec)
        except InvalidSpecifier as e:
            raise ConfigError(f"python 版本约束非法: {python_spec!r}") from e
        if not spec.contains(platform.python_version()):
            raise ConfigError(
                f"当前 Python {platform.python_version()} 不满足 {python_spec}")

    # ---- provides / hooks（发现期只做原始形状校验） ---- #
    provides_raw = raw.get("provides")
    if provides_raw is None:
        provides: FreeDict = {}
    elif not isinstance(provides_raw, dict):
        raise ConfigError(
            f"plugin.json 的 provides 必须是对象（类别 → 声明）：{provides_raw!r}")
    else:
        provides = dict(provides_raw)
    hooks = _parse_hooks(raw.get("hooks"))

    # ---- user_params（插件配置提示，留在顶层） ---- #
    user_params = _str_list(raw.get("user_params"), "user_params")

    # ---- enabled / priority / requires ---- #
    _enabled_raw = raw.get("enabled", True)
    # 裸 bool("false") == True：与 lectora.components.config 的布尔解析同口径
    enabled = (_enabled_raw if isinstance(_enabled_raw, bool)
               else str(_enabled_raw).strip().lower()
               in ("1", "true", "yes", "on"))
    try:
        priority = int(raw.get("priority", 100))
    except (TypeError, ValueError) as e:
        raise ConfigError("plugin.json 的 priority 必须是整数") from e
    requires = _parse_requires(raw.get("requires"))

    return PluginManifest(
        id=ident_raw,
        name=name,
        version=version,
        api_version=api_version,
        description=str(raw.get("description") or ""),
        author=str(raw.get("author") or ""),
        python=python_spec,
        enabled=enabled,
        priority=priority,
        requires=requires,
        provides=provides,
        hooks=hooks,
        user_params=user_params,
    )


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

def _parse_hooks(value: Any) -> dict[str, str]:
    """``hooks`` 封闭对象：未知挂钩名/非法引用直接报错。"""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError("plugin.json 的 hooks 必须是对象（挂钩名 → 引用）")
    out: dict[str, str] = {}
    for key, raw in value.items():
        name = str(key or "").strip()
        if name not in _KNOWN_HOOKS:
            raise ConfigError(
                f"plugin.json 的 hooks 含未知挂钩 {name!r}"
                f"（可用：{'、'.join(_KNOWN_HOOKS)}）")
        if not isinstance(raw, str):
            raise ConfigError(
                f"plugin.json 的 hooks.{name} 必须是引用字符串：{raw!r}")
        ref = raw.strip()
        dotted, sep, attr = ref.partition(":")
        if not sep or not dotted or not attr or ":" in attr:
            raise ConfigError(
                f"plugin.json 的 hooks.{name} 应为 'pkg.mod:ATTR' 格式：{ref!r}")
        out[name] = ref
    return out


def _parse_requires(value: Any) -> dict[str, str]:
    """插件间依赖：``{"id": ">=1.0,<2"}``；约束先校验语法，匹配留到加载期。"""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError("plugin.json 的 requires 必须是对象（插件 id → 版本约束）")
    out: dict[str, str] = {}
    for raw_id, raw_spec in value.items():
        pid = str(raw_id or "").strip()
        if not pid:
            raise ConfigError("plugin.json 的 requires 含空插件 id")
        try:
            Identifier.parse(f"{pid}:x")
            if "/" in pid or has_dotdot(pid):
                raise ValueError("不能包含路径分隔符或 ..")
        except ValueError as e:
            raise ConfigError(
                f"plugin.json 的 requires 插件 id 非法：{pid!r}（{e}）") from e
        spec = str(raw_spec or "").strip()
        if spec and spec != "*":
            try:
                SpecifierSet(spec)
            except InvalidSpecifier as e:
                raise ConfigError(
                    f"plugin.json 的 requires.{pid} 版本约束非法：{spec!r}") from e
        out[pid] = spec
    return out


def _str_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ConfigError(f"plugin.json 的 {field_name} 必须是数组")
    out: list[str] = []
    for x in value:
        s = str(x).strip()
        if s:
            out.append(s)
    return out


def satisfies_version(version: str, spec: str) -> bool:
    """插件版本是否满足依赖约束；空串 / ``*`` 表示不限版本。"""
    raw = str(spec or "").strip()
    if not raw or raw == "*":
        return True
    try:
        return SpecifierSet(raw).contains(Version(version))
    except (InvalidSpecifier, InvalidVersion):
        return False
