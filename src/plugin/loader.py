# -*- coding: utf-8 -*-
"""插件发现与加载：文件夹 + zip。"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from ..core.config import AppConfig
from ..core.console import get_logger
from .deps import check_requirements
from .kinds import KIND_SPECS
from .manifest import PluginManifest, parse_manifest
from .overlay import load_overlay
from .registry import PluginRegistry
from .root import PluginRoot
from .sandbox import configure_sandbox
from .trust import (ask_user, compute_hash, is_trusted, load_trusted,
                    make_trusted_entry, save_trusted)

if TYPE_CHECKING:
    from ..core.config import AppConfig

_log = get_logger("plugin.loader")


class _Skip(Exception):
    """插件被跳过（非错误，例如禁用 / 未信任）。"""


# --------------------------------------------------------------------------- #
# 信任表路径（data/lock/plugin-lock.json）
# --------------------------------------------------------------------------- #

def _trusted_path(config: "AppConfig") -> Path:
    return config.data_dir / "lock" / "plugin-lock.json"


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #

def load_plugins(config: "AppConfig") -> PluginRegistry:
    """发现并加载 ``config.snapshot.plugins`` 下的所有插件。

    单插件失败不影响其他插件；``config.snapshot.plugin.strict=True`` 时
    立即抛出。
    """
    registry = PluginRegistry()
    plugins_dir: Path = config.snapshot.plugins
    if not plugins_dir.is_dir():
        _log.debug("plugin dir 不存在: %s", plugins_dir)
        return registry

    sandbox = getattr(config.snapshot.plugin, "sandbox", None)
    if sandbox is not None and not bool(getattr(sandbox, "enabled", True)):
        _log.warning("插件沙箱已关闭（plugin.sandbox.enabled=false）："
                     "插件代码以全权限运行")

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
                _log.debug("插件 %s 已禁用，跳过", manifest.id)
                continue
            found.append((manifest.priority, manifest.id, entry,
                          root, manifest))
        except Exception as e:
            _warn(f"插件 {entry.name} 解析失败：{_fmt(e)}")
            _log.debug("插件 %s manifest 异常", entry.name, exc_info=True)
            if config.snapshot.plugin.strict:
                raise

    # -------- 阶段 2：按 priority 升序、同优先级按 **id**（后者覆盖前者） -------- #
    # 同级次序用 id 而非目录名：加载顺序决定同名覆盖的胜负，不能取决于文件夹叫什么。
    found.sort(key=lambda x: (x[0], x[1]))
    _log.debug("发现 %d 个可用插件", len(found))

    # -------- 阶段 3：逐个加载 -------- #
    for _priority, _name, entry, root, manifest in found:
        try:
            deps_missing = check_requirements(root)
            if deps_missing and config.snapshot.plugin.strict:
                raise _Skip("依赖缺失：" + "; ".join(deps_missing))

            hash_ = compute_hash(root)
            if not config.snapshot.plugin.trusted \
                    and not is_trusted(manifest.id, hash_, trusted):
                if not ask_user(manifest.id, manifest, root,
                                not deps_missing, hash_=hash_):
                    _warn(f"插件 {manifest.id} 未信任，跳过")
                    registry.status[manifest.id] = "untrusted"
                    continue
                trusted[manifest.id] = make_trusted_entry(
                    hash_, manifest.version)
                trust_dirty = True

            configure_sandbox(root, manifest, config)
            _register(manifest, root, registry)
            overlay_n = _merge_overlay(manifest.id, config.data_dir,
                                       registry)
            registry.status[manifest.id] = "ok"
            _log.debug(
                "插件 %s 已加载（声明 %d 条 + 本地覆盖 %d 件：%s）",
                manifest.id, len(manifest.declarations), overlay_n,
                ", ".join(f"{d.kind}={d.label}"
                          for d in manifest.declarations) or "-",
            )

            if deps_missing:
                _warn(f"插件 {manifest.id} 依赖缺失（已忽略）："
                      + "; ".join(deps_missing))

        except _Skip as e:
            _warn(f"插件 {entry.name} 跳过：{e}")
            registry.status[manifest.id] = f"skip: {e}"
        except Exception as e:
            _warn(f"插件 {entry.name} 加载失败：{_fmt(e)}")
            _log.debug("插件 %s 加载异常", entry.name, exc_info=True)
            registry.status[manifest.id] = f"error: {e}"
            if config.snapshot.plugin.strict:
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
    """把声明列表登记进贡献表 —— 类别表驱动，**一条循环覆盖全部类别**。

    每个类别的解析与展开都在 ``KIND_SPECS`` 里（见 ``plugin/kinds.py``），
    新增类别不需要在这里加分支。
    """
    ns = manifest.id
    for decl in manifest.declarations:
        spec = KIND_SPECS.get(decl.kind)
        if spec is None:               # parse_provides 已拦，防御性兜底
            raise RuntimeError(f"未知贡献类别：{decl.kind!r}")
        for contrib in spec.expand(decl, root, ns):
            registry.contributions.contribute(
                contrib.kind, contrib.ident, contrib.data, name=contrib.name,
                description=contrib.description, source=contrib.source)
    registry.manifests[ns] = manifest


def _merge_overlay(ns: str, data_dir: Path,
                   registry: PluginRegistry) -> int:
    """把本地覆盖层合并进贡献表，返回合并件数。

    必须在 ``_register`` **之后**：``contribute`` 是同名后写覆盖先写，顺序决定
    覆盖层优先于插件自带声明（用户本地决定优先）。

    覆盖层是用户 / 脚本追加的数据型贡献（落点 ``data/plugins/<ns>/``，与插件配置
    同目录），插件目录因此保持只读、内容指纹稳定。解析失败按插件加载失败处理 ——
    fail-loud：静默忽略的表现是「我加的那本书莫名不见了」。
    """
    contributors = load_overlay(data_dir, ns)
    for c in contributors:
        registry.contributions.contribute(
            c.kind, c.ident, c.data, name=c.name,
            description=c.description, source=c.source)
    return len(contributors)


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

    #: **目录名**（文件夹名）：只用于发现、路径展示与「连 id 都读不出来」时的诊断，
    #: **不是身份** —— 身份是 :attr:`id`。
    name: str
    entry: Path
    root: Optional[PluginRoot]
    manifest: Optional[PluginManifest]
    parse_error: str = ""
    deps_missing: list[str] = field(default_factory=list)
    digest: str = ""
    trusted: bool = False

    @property
    def id(self) -> str:
        """插件 id（命名空间 / 唯一识别指标）；解析失败时回落目录名**仅供诊断**。

        目录名只是文件夹名 —— 身份来自声明（``plugin.json`` 的 ``id``）。
        """
        return self.manifest.id if self.manifest is not None else self.name

    @property
    def display_name(self) -> str:
        """展示名：``manifest.name`` 缺省时回落 id（**仅展示**）。"""
        if self.manifest is not None:
            return self.manifest.display_name
        return self.name

    @property
    def enabled(self) -> bool:
        return bool(self.manifest and self.manifest.enabled)

    @property
    def priority(self) -> int:
        return self.manifest.priority if self.manifest else 100


def discover_plugins(config: AppConfig) -> list[PluginInfo]:
    """只读发现插件：manifest 解析 + 依赖检查 + 信任状态。

    不 import 插件模块、不询问信任、不写 trusted.json。
    """
    plugins_dir: Path = config.snapshot.plugins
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
            info.trusted = is_trusted(manifest.id, info.digest, trusted)
        out.append(info)
    return out