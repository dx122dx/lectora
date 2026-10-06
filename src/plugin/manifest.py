# -*- coding: utf-8 -*-
"""plugin.json 解析与校验。"""
from __future__ import annotations

import json
import platform
from dataclasses import dataclass, field
from typing import Any, NotRequired, TypedDict

from packaging.specifiers import InvalidSpecifier, SpecifierSet

from ..core.config import ConfigError, read_text_smart
from .root import PluginRoot

SUPPORTED_API_VERSIONS = (1,)


class PluginManifestRaw(TypedDict):
    """plugin.json 的已知键契约（未知键放行；详见 :class:`PluginManifest`）。"""

    name: str
    version: str
    api_version: int
    description: NotRequired[str]
    author: NotRequired[str]
    python: NotRequired[str]
    enabled: NotRequired[bool]
    priority: NotRequired[int]
    modules: NotRequired[dict[str, str]]
    bundles: NotRequired[dict[str, str]]
    sources: NotRequired[list[str]]
    export_configs: NotRequired[list[str]]
    user_params: NotRequired[list[str]]

@dataclass
class PluginManifest:
    name: str
    version: str
    api_version: int
    description: str = ""
    author: str = ""
    python: str = ""
    enabled: bool = True
    priority: int = 100
    modules: dict[str, str] = field(default_factory=dict)
    bundles: dict[str, str] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)
    export_configs: list[str] = field(default_factory=list)
    # 可配置键的建议值（可选声明；plugins config set 用它做提示，不硬校验）
    user_params: list[str] = field(default_factory=list)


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
    from ..typecheck import check_meta
    check_meta(raw, PluginManifestRaw, where="plugin.json")

    # ---- 必填字段 ---- #
    name = str(raw.get("name") or "").strip()
    if not name:
        raise ConfigError("plugin.json 缺少 name")
    if name != root.name:
        raise ConfigError(
            f"plugin.json 的 name={name!r} 与目录名 {root.name!r} 不一致")

    version = str(raw.get("version") or "").strip()
    if not version:
        raise ConfigError("plugin.json 缺少 version")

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

    # ---- modules / bundles（ref 形式：pkg.mod:ATTR） ---- #
    modules = _ref_map(raw.get("modules"), "modules")
    bundles = _ref_map(raw.get("bundles"), "bundles")

    # ---- sources / export_configs / user_params ---- #
    sources = _str_list(raw.get("sources"), "sources")
    export_configs = _str_list(raw.get("export_configs"), "export_configs")
    user_params = _str_list(raw.get("user_params"), "user_params")
    for rel in (*sources, *export_configs):
        if ".." in rel or rel.startswith(("/", "\\")):
            raise ConfigError(
                f"plugin.json 里不允许包含 .. 或绝对路径: {rel!r}")

    # ---- enabled / priority ---- #
    _enabled_raw = raw.get("enabled", True)
    # 裸 bool("false") == True：与 core.config 的布尔解析同口径
    enabled = (_enabled_raw if isinstance(_enabled_raw, bool)
               else str(_enabled_raw).strip().lower()
               in ("1", "true", "yes", "on"))
    try:
        priority = int(raw.get("priority", 100))
    except (TypeError, ValueError) as e:
        raise ConfigError("plugin.json 的 priority 必须是整数") from e

    return PluginManifest(
        name=name,
        version=version,
        api_version=api_version,
        description=str(raw.get("description") or ""),
        author=str(raw.get("author") or ""),
        python=python_spec,
        enabled=enabled,
        priority=priority,
        modules=modules,
        bundles=bundles,
        sources=sources,
        export_configs=export_configs,
        user_params=user_params,
    )


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

def _ref_map(value: Any, field_name: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"plugin.json 的 {field_name} 必须是对象")
    out: dict[str, str] = {}
    for key, ref in value.items():
        ref_s = str(ref).strip()
        if ":" not in ref_s:
            raise ConfigError(
                f"{field_name}.{key} 应为 'pkg.mod:ATTR' 格式，"
                f"得到 {ref_s!r}")
        out[str(key)] = ref_s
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