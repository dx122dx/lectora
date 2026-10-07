# -*- coding: utf-8 -*-
"""插件发现与加载：文件夹 + zip。"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from ..core.config import (format_identifier, normalize_formats,
                           parse_json_list, source_from_item)
from ..core.console import get_logger
from ..core.identifier import Identifier
from ..core.types import BundleManifest
from ..core.types import register as register_bundle
from ..module import Module
from .contribution import (KIND_FORMAT, KIND_MODULE, KIND_SOURCE,
                           source_plugin)
from .deps import check_requirements
from .manifest import PluginManifest, parse_manifest
from .registry import PluginRegistry
from .root import PluginRoot
from .trust import (ask_user, compute_hash, is_trusted, load_trusted,
                    make_trusted_entry, save_trusted)

if TYPE_CHECKING:
    from ..core.config import AppConfig

_log = get_logger("plugin.loader")


class _Skip(Exception):
    """插件被跳过（非错误，例如禁用 / 未信任）。"""


# --------------------------------------------------------------------------- #
# 信任表路径（K3：data/lock/plugin-lock.json）
# --------------------------------------------------------------------------- #

def _trusted_path(config: "AppConfig") -> Path:
    return config.lock_dir / "plugin-lock.json"


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #

def load_plugins(config: "AppConfig") -> PluginRegistry:
    """发现并加载 ``config.plugins_dir`` 下的所有插件。

    单插件失败不影响其他插件；``config.plugin_strict=True`` 时立即抛出。
    """
    registry = PluginRegistry()
    plugins_dir: Path = config.plugins_dir
    if not plugins_dir.is_dir():
        _log.debug("plugin dir 不存在: %s", plugins_dir)
        return registry

    trusted_path = _trusted_path(config)
    trusted = load_trusted(trusted_path)
    trust_dirty = False

    # -------- 阶段 1：发现 + 解析 manifest -------- #
    found: list[tuple[int, str, Path, PluginRoot, PluginManifest]] = []
    for entry in _discover(plugins_dir):
        try:
            root = _make_root(entry)
            manifest = parse_manifest(root)
            if not manifest.enabled:
                _log.debug("插件 %s 已禁用，跳过", manifest.name)
                continue
            found.append((manifest.priority, entry.name, entry,
                          root, manifest))
        except Exception as e:
            _warn(f"插件 {entry.name} 解析失败：{_fmt(e)}")
            _log.debug("插件 %s manifest 异常", entry.name, exc_info=True)
            if config.plugin_strict:
                raise

    # -------- 阶段 2：按 priority 升序（后者覆盖前者） -------- #
    found.sort(key=lambda x: (x[0], x[1]))
    _log.debug("发现 %d 个可用插件", len(found))

    # -------- 阶段 3：逐个加载 -------- #
    for _priority, _name, entry, root, manifest in found:
        try:
            deps_missing = check_requirements(root)
            if deps_missing and config.plugin_strict:
                raise _Skip("依赖缺失：" + "; ".join(deps_missing))

            hash_ = compute_hash(root)
            if not config.plugin_trusted \
                    and not is_trusted(manifest.name, hash_, trusted):
                if not ask_user(manifest.name, manifest, root,
                                not deps_missing, hash_=hash_):
                    _warn(f"插件 {manifest.name} 未信任，跳过")
                    registry.status[manifest.name] = "untrusted"
                    continue
                trusted[manifest.name] = make_trusted_entry(
                    hash_, manifest.version)
                trust_dirty = True

            _register(manifest, root, registry)
            registry.status[manifest.name] = "ok"
            _log.debug(
                "插件 %s 已加载（模块 %d / 数据源 %d / 格式 %d）",
                manifest.name, len(manifest.modules),
                len(manifest.sources), len(manifest.export_configs),
            )

            if deps_missing:
                _warn(f"插件 {manifest.name} 依赖缺失（已忽略）："
                      + "; ".join(deps_missing))

        except _Skip as e:
            _warn(f"插件 {entry.name} 跳过：{e}")
            registry.status[manifest.name] = f"skip: {e}"
        except Exception as e:
            _warn(f"插件 {entry.name} 加载失败：{_fmt(e)}")
            _log.debug("插件 %s 加载异常", entry.name, exc_info=True)
            registry.status[manifest.name] = f"error: {e}"
            if config.plugin_strict:
                raise

    if trust_dirty:
        try:
            save_trusted(trusted_path, trusted)
        except OSError as e:
            _warn(f"保存信任列表失败：{e}")

    return registry


# --------------------------------------------------------------------------- #
# 发现 / 构造
# --------------------------------------------------------------------------- #

def _discover(plugins_dir: Path) -> list[Path]:
    """返回候选插件条目（按名字排序）：目录 或 ``*.zip``。"""
    out: list[Path] = []
    try:
        entries = sorted(plugins_dir.iterdir(), key=lambda x: x.name)
    except OSError:
        return out
    for p in entries:
        if p.name.startswith((".", "_")):
            continue
        if p.is_dir():
            out.append(p)
        elif p.is_file() and p.suffix.lower() == ".zip":
            out.append(p)
    return out


def _make_root(entry: Path) -> PluginRoot:
    """Path → PluginRoot。"""
    if entry.is_dir():
        return PluginRoot(entry.name, folder=entry)

    if entry.is_file() and entry.suffix.lower() == ".zip":
        name = entry.stem
        inner = detect_zip_inner(entry)
        return PluginRoot(name, zip_path=entry, inner=inner)

    raise ValueError(f"不是有效的插件条目: {entry}")


def detect_zip_inner(zip_path: Path) -> str:
    """探测 zip 内的顶层目录（GitHub 风格下沉）。"""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if not infos:
                return ""
            names = [i.filename for i in infos]

            if any("/" not in n for n in names):
                return ""

            top_dirs = {n.split("/", 1)[0] for n in names}
            if len(top_dirs) != 1:
                return ""

            inner = top_dirs.pop()
            if f"{inner}/plugin.json" in zf.namelist():
                return inner
            return ""
    except (OSError, zipfile.BadZipFile):
        return ""


# --------------------------------------------------------------------------- #
# 注册
# --------------------------------------------------------------------------- #

def _register(manifest: PluginManifest, root: PluginRoot,
              registry: PluginRegistry) -> None:
    ns = manifest.name

    # ---- 模块 ---- #
    for mod_name, ref in manifest.modules.items():
        obj = _load_attr(root, ref, mod_name, "模块")

        if not isinstance(obj, Module):
            raise RuntimeError(
                f"模块 {mod_name}：{ref} 不是 Module 实例"
                f"（实际 {type(obj).__name__}）")
        if obj.manifest.name != mod_name:
            raise RuntimeError(
                f"模块注册名 {mod_name!r} 与 ModuleManifest.name "
                f"{obj.manifest.name!r} 不一致")

        obj.manifest.namespace = ns
        registry.contributions.contribute(
            KIND_MODULE, Identifier(ns, mod_name), obj,
            description=obj.manifest.description, source=source_plugin(ns))

    # ---- bundles ---- #
    for kind, ref in manifest.bundles.items():
        obj = _load_attr(root, ref, kind, "bundle")
        if not isinstance(obj, BundleManifest):
            raise RuntimeError(
                f"bundle {kind}：{ref} 不是 BundleManifest 实例"
                f"（实际 {type(obj).__name__}）")
        if obj.kind != kind:
            raise RuntimeError(
                f"bundle 注册名 {kind!r} 与 BundleManifest.kind "
                f"{obj.kind!r} 不一致")

        register_bundle(obj, namespace=ns)

    # ---- 数据源 ---- #
    for rel in manifest.sources:
        try:
            text = root.read_text(rel)
        except (OSError, ValueError, KeyError) as e:
            raise RuntimeError(f"读取 sources 文件 {rel} 失败：{e}") from e
        raw = parse_json_list(rel, text, kind="数据源")
        for item in raw:
            # 身份取自条目自身（``name`` 可写 ns:bare，裸名按本插件命名空间）
            info = source_from_item(item, namespace=ns)
            registry.contributions.contribute(
                KIND_SOURCE, Identifier(info.namespace, info.name), info,
                description=info.description, source=source_plugin(ns))

    # ---- 导出格式 ---- #
    for rel in manifest.export_configs:
        try:
            text = root.read_text(rel)
        except (OSError, ValueError, KeyError) as e:
            raise RuntimeError(
                f"读取 export config 文件 {rel} 失败：{e}") from e
        raw = parse_json_list(rel, text, kind="导出格式")
        # 插件格式的 name 归一成 ns:bare（裸名 = 本插件命名空间）
        for fmt in normalize_formats(raw, namespace=ns):
            registry.contributions.contribute(
                KIND_FORMAT, format_identifier(fmt), fmt,
                description=str(fmt.get("description") or ""),
                source=source_plugin(ns))

    registry.manifests[ns] = manifest


def _load_attr(root: PluginRoot, ref: str, key: str, what: str):
    """解析 ``'pkg.mod:ATTR'`` 引用，返回属性对象。"""
    dotted, _, attr = ref.partition(":")
    attr = attr or "MODULE"
    try:
        mod = root.import_module(dotted)
    except Exception as e:
        raise RuntimeError(f"{what} {key}：import {dotted!r} 失败：{e}") from e
    try:
        return getattr(mod, attr)
    except AttributeError as e:
        raise RuntimeError(
            f"{what} {key}：{ref} 中未找到属性 {attr}") from e


def _warn(msg: str) -> None:
    _log.warning("  %s", msg)


def _fmt(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


# --------------------------------------------------------------------------- #
# 只读发现（供 `plugins` 诊断命令使用）：不 import 插件代码、不询问信任
# --------------------------------------------------------------------------- #


@dataclass
class PluginInfo:
    """一次只读发现的结果（无任何副作用）。"""

    name: str
    entry: Path
    root: Optional[PluginRoot]
    manifest: Optional[PluginManifest]
    parse_error: str = ""
    deps_missing: list[str] = field(default_factory=list)
    digest: str = ""
    trusted: bool = False

    @property
    def enabled(self) -> bool:
        return bool(self.manifest and self.manifest.enabled)

    @property
    def priority(self) -> int:
        return self.manifest.priority if self.manifest else 100


def discover_plugins(config) -> list[PluginInfo]:
    """只读发现插件：manifest 解析 + 依赖检查 + 信任状态。

    不 import 插件模块、不询问信任、不写 trusted.json。
    """
    plugins_dir: Path = config.plugins_dir
    if not plugins_dir.is_dir():
        return []
    trusted_path = _trusted_path(config)
    trusted = load_trusted(trusted_path)
    out: list[PluginInfo] = []
    for entry in _discover(plugins_dir):
        root: Optional[PluginRoot] = None
        manifest: Optional[PluginManifest] = None
        parse_error = ""
        try:
            root = _make_root(entry)
            manifest = parse_manifest(root)
        except Exception as e:
            parse_error = _fmt(e)

        info = PluginInfo(
            name=entry.name,
            entry=entry,
            root=root,
            manifest=manifest,
            parse_error=parse_error,
        )
        if manifest is not None and root is not None:
            info.deps_missing = check_requirements(root)
            info.digest = compute_hash(root)
            info.trusted = is_trusted(manifest.name, info.digest, trusted)
        out.append(info)
    return out