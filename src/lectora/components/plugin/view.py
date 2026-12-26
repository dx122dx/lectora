# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件视图：发现 / manifest / 依赖 / 信任（**不 import 插件代码**）。

两段式加载的下一段是 :func:`..plugin.loader.load_plugins`：它拿同一份视图去
导入代码并登记贡献。视图与加载各发现一遍会让「指纹 / 信任判定」出现两份口径
—— 并且 ``plugins`` 诊断命令承诺不执行插件代码，只能走视图。

信任表的读写也在这里：路径来自 ``Paths.plugin_trust``，一次发现只读一次表。
"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional

from lectora.utils.console import get_logger
from lectora.components.paths.layout import Paths
from lectora.utils.deps import check_requirements
from lectora.typecheck import FreeDict

from .manifest import PluginManifest, parse_manifest, satisfies_version
from .root import PluginModuleCache, PluginRoot
from .settings import PluginSettingsStore
from .trust import (compute_hash, is_trusted, load_trusted, make_trusted_entry,
                    save_trusted)

if TYPE_CHECKING:
    from lectora.components.config import AppConfig
    from lectora.core.bootstrap import Boot

_log = get_logger("plugin.view")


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
    #: 插件间 ``requires`` 的静态问题（缺失 / 禁用 / 版本不符 / 循环）
    requires_missing: list[str] = field(default_factory=list)
    digest: str = ""
    trusted: bool = False
    #: 随发行版打包的内置插件：来源可验证，加载时自动受信。
    builtin: bool = False
    #: 插件 id 与其他条目冲突时的原因（内置优先；后者不加载）。
    conflict: str = ""

    @property
    def error(self) -> str:
        """发现期不可加载的原因（解析失败优先，其次 id 冲突）。"""
        return self.parse_error or self.conflict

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


class PluginView:
    """插件的只读视图：发现、信任判定、信任表写入。

    ``infos()`` 首次调用才扫盘（manifest 解析 + 依赖检查 + 内容指纹）并缓存；
    加载顺序 = ``(priority, id)`` 升序，后者覆盖前者 —— 同级次序用 id 而非目录
    名，同名覆盖的胜负不能取决于文件夹叫什么。
    """

    def __init__(self, paths: Paths, *, strict: bool = False,
                 assume_trusted: bool = False,
                 overrides: Optional[Mapping[str, FreeDict]] = None,
                 builtin_dir: Optional[Path] = None
                 ) -> None:
        self.paths: Paths = paths
        self.strict: bool = bool(strict)
        self.assume_trusted: bool = bool(assume_trusted)
        self.builtin_dir: Path = (Path(builtin_dir) if builtin_dir is not None
                                  else _default_builtin_dir())
        self._infos: Optional[list[PluginInfo]] = None
        self._trusted: Optional[FreeDict] = None
        #: 插件模块命名空间缓存：与发现结果同生命周期，reload 一并丢弃
        self._module_cache: PluginModuleCache = PluginModuleCache()
        #: 插件配置读写与本次运行的 ``-cplugin:`` 覆盖
        self.settings: PluginSettingsStore = PluginSettingsStore(
            paths.data_dir, overrides=overrides)

    @classmethod
    def from_boot(cls, boot: "Boot", config: "AppConfig", *,
                  overrides: Optional[Mapping[str, FreeDict]] = None
                  ) -> "PluginView":
        snap = config.snapshot
        return cls(Paths.from_boot(boot, snap),
                   strict=bool(snap.plugin.strict),
                   assume_trusted=bool(snap.plugin.trusted),
                   overrides=overrides)

    # ---- 发现 ---- #

    def infos(self) -> list[PluginInfo]:
        """全部候选插件（按加载顺序）；解析失败的单条照常返回。"""
        if self._infos is None:
            self._infos = discover(self.paths.plugin_code_dir, self.trusted(),
                                   self._module_cache,
                                   builtin_dir=self.builtin_dir)
        return self._infos

    def find(self, names: list[str]) -> tuple[list[PluginInfo], list[str]]:
        """按插件 id 过滤；返回 ``(命中, 未找到)``。

        handle **只认插件 id**（``plugin.json`` 的 ``id``）：目录名只是文件夹名，
        与身份无关 —— 拿目录名当别名会让同一插件有两个「名字」。
        """
        infos = self.infos()
        if not names:
            return list(infos), []
        # 冲突败出条目仍出现在 infos() 供诊断，但按 id 查找必须命中实际可加载的赢家
        by_id = {info.id: info for info in infos if not info.conflict}
        hits: list[PluginInfo] = []
        missing: list[str] = []
        for name in names:
            info = by_id.get(name)
            if info is None:
                missing.append(name)
            else:
                hits.append(info)
        return hits, missing

    def reload(self) -> None:
        """丢弃发现、信任表与插件模块缓存（下次访问重新读盘）。"""
        self._infos = None
        self._trusted = None
        self._module_cache.clear()

    # ---- 信任 ---- #

    @property
    def trust_path(self) -> Path:
        return self.paths.plugin_trust

    def trusted(self) -> FreeDict:
        """信任表（首次访问才读；坏表按空表处理）。"""
        if self._trusted is None:
            self._trusted = load_trusted(self.trust_path)
        return self._trusted

    def is_trusted(self, info: PluginInfo) -> bool:
        return (info.builtin or self.assume_trusted or is_trusted(
            info.id, info.digest, self.trusted()))

    def mark_trusted(self, info: PluginInfo) -> None:
        """写入一条信任记录（``info`` 必须已解析出 manifest）。"""
        if info.manifest is None:
            raise ValueError(f"插件 {info.id} 解析失败，不能写入信任表")
        self.trusted()[info.id] = make_trusted_entry(
            info.digest, info.manifest.version)
        self.save()

    def untrust(self, keys: set[str]) -> list[str]:
        """按 id 撤信任；返回实际撤销的键（不在表里的不算）。"""
        table = self.trusted()
        removed = [key for key in sorted(keys) if key in table]
        for key in removed:
            del table[key]
        if removed:
            self.save()
        return removed

    def save(self) -> None:
        try:
            save_trusted(self.trust_path, self.trusted())
        except OSError as e:                # 写盘失败不阻断：下次启动会再问一次
            _log.warning("保存信任表失败：%s", e)


# --------------------------------------------------------------------------- #
# 发现（纯文件读取）
# --------------------------------------------------------------------------- #

def _default_builtin_dir() -> Path:
    """随包发行的内置插件目录（不存在时视为没有内置插件）。"""
    return Path(__file__).resolve().parents[2] / "builtin_plugins"


def discover(plugins_dir: Path, trusted: FreeDict,
             module_cache: PluginModuleCache, *,
             builtin_dir: Optional[Path] = None) -> list[PluginInfo]:
    """只读发现插件：manifest 解析 + 依赖检查 + 信任状态。

    内置插件目录先扫，且自动受信；用户目录里与内置或其他条目重复的 id 标为
    冲突，不进入加载。不 import 插件模块、不询问信任、不写信任表；
    ``module_cache`` 只是随 ``PluginRoot`` 一起交给后续加载阶段。
    """
    out: list[PluginInfo] = []
    seen: dict[str, PluginInfo] = {}
    sources: list[tuple[Path, bool]] = []
    if builtin_dir is not None:
        sources.append((Path(builtin_dir), True))
    sources.append((Path(plugins_dir), False))

    for directory, is_builtin in sources:
        if not directory.is_dir():
            continue
        for entry in _discover(directory):
            root: Optional[PluginRoot] = None
            manifest: Optional[PluginManifest] = None
            parse_error = ""
            try:
                root = _make_root(entry, module_cache)
                manifest = parse_manifest(root)
            except Exception as e:
                parse_error = f"{type(e).__name__}: {e}"

            info = PluginInfo(name=entry.name, entry=entry, root=root,
                              manifest=manifest, parse_error=parse_error,
                              builtin=is_builtin)
            if manifest is not None and root is not None:
                info.deps_missing = check_requirements(root)
                info.digest = compute_hash(root)
                info.trusted = is_builtin or is_trusted(
                    manifest.id, info.digest, trusted)
                owner = seen.get(manifest.id)
                if owner is not None:
                    info.conflict = (
                        f"插件 id {manifest.id!r} 已被 {owner.entry} 占用")
                    info.trusted = False
                else:
                    seen[manifest.id] = info
            out.append(info)
    out.sort(key=lambda i: (i.priority, i.id))
    by_id = {info.manifest.id: info for info in out
             if info.manifest is not None and not info.conflict}
    for info in out:
        if info.manifest is None or info.conflict:
            continue
        info.requires_missing = _requires_issues(by_id, info.manifest.id)
    changed = True
    while changed:
        changed = False
        for info in out:
            if info.manifest is None or info.conflict:
                continue
            for dep_id in info.manifest.requires:
                dep = by_id.get(dep_id)
                if dep is None or not dep.requires_missing:
                    continue
                reason = f"依赖 {dep_id} 不可用"
                if reason not in info.requires_missing:
                    info.requires_missing.append(reason)
                    changed = True
    return out


def _requires_issues(by_id: dict[str, PluginInfo],
                     plugin_id: str) -> list[str]:
    """``requires`` 静态诊断（与加载期同口径）。"""
    info = by_id.get(plugin_id)
    if info is None or info.manifest is None:
        return []
    issues: list[str] = []
    for dep_id, spec in info.manifest.requires.items():
        dep = by_id.get(dep_id)
        if dep is None or dep.manifest is None:
            issues.append(f"缺少依赖 {dep_id}")
        elif not dep.enabled:
            issues.append(f"依赖 {dep_id} 已禁用")
        elif not satisfies_version(dep.manifest.version, spec):
            issues.append(
                f"依赖 {dep_id} 版本 {dep.manifest.version} 不满足 {spec}")
    if _has_cycle(by_id, plugin_id):
        issues.append("插件依赖存在循环")
    return issues


def _has_cycle(by_id: dict[str, PluginInfo], plugin_id: str) -> bool:
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(pid: str) -> bool:
        if pid in visiting:
            return True
        if pid in done:
            return False
        info = by_id.get(pid)
        if info is None or info.manifest is None:
            return False
        visiting.add(pid)
        for dep in info.manifest.requires:
            if dep in by_id and visit(dep):
                return True
        visiting.remove(pid)
        done.add(pid)
        return False

    return visit(plugin_id)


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


def _make_root(entry: Path, module_cache: PluginModuleCache) -> PluginRoot:
    """Path → PluginRoot。"""
    if entry.is_dir():
        return PluginRoot(entry.name, folder=entry, cache=module_cache)

    if entry.is_file() and entry.suffix.lower() == ".zip":
        name = entry.stem
        inner = detect_zip_inner(entry)
        return PluginRoot(name, zip_path=entry, inner=inner,
                          cache=module_cache)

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


__all__ = ["PluginInfo", "PluginView", "detect_zip_inner", "discover"]
