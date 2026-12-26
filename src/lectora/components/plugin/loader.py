# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件加载：依赖解析 → 信任 → 导入代码并登记贡献。

发现 / 指纹 / 信任判定都在 ``plugin.view`` —— 这里只做「依赖图 + 代码加载 +
登记」，拿的是同一份 :class:`PluginView`，不重新扫盘、不重算指纹。

插件间依赖是硬依赖（``requires``）：被依赖插件缺失、版本不符、已禁用、未受信
或加载失败时，依赖它的插件都不激活。激活顺序先看依赖拓扑，其次才按
``(priority, id)``；单插件失败不影响无关插件，``view.strict=True`` 时立即抛出。
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Optional

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from lectora.utils.console import get_logger
from .contribution import KIND_ORIGIN, KIND_RUNNER, UNIQUE_KINDS
from .kinds import KIND_SPECS
from .manifest import PluginManifest
from .overlay import load_overlay
from .registry import PluginRegistry
from .root import PluginRoot
from .trust import ask_user
from .view import PluginInfo, PluginView

if TYPE_CHECKING:
    from lectora.core.session import Session

_log = get_logger("plugin.loader")


class _Skip(Exception):
    """插件被跳过（非错误，例如未信任）。"""


def satisfies_version(version: str, spec: str) -> bool:
    """插件版本是否满足依赖约束；空串 / ``*`` 表示不限版本。"""
    raw = str(spec or "").strip()
    if not raw or raw == "*":
        return True
    try:
        return SpecifierSet(raw).contains(Version(version))
    except (InvalidSpecifier, InvalidVersion):
        return False


def load_plugins(view: PluginView, *,
                 targets: Optional[Iterable[str]] = None,
                 session: Optional["Session"] = None) -> PluginRegistry:
    """加载 ``view`` 里可用的插件，返回贡献聚合注册表。

    ``targets`` 给定时只激活这些插件及其依赖闭包（CLI 插件命令按需加载用）；
    其他插件既不导入也不询问信任。
    """
    registry = PluginRegistry(view=view)
    infos = view.infos()

    by_id: dict[str, PluginInfo] = {}
    candidates: dict[str, PluginInfo] = {}
    for info in infos:
        if info.conflict:
            _warn(f"插件 {info.entry.name} 冲突：{info.conflict}")
            registry.issues.append(f"{info.entry.name}: {info.conflict}")
            continue
        manifest = info.manifest
        root = info.root
        if info.parse_error or manifest is None or root is None:
            _warn(f"插件 {info.entry.name} 解析失败：{info.parse_error}")
            registry.status[info.id] = f"error: {info.parse_error}"
            if view.strict:
                raise RuntimeError(info.parse_error)
            continue
        by_id[manifest.id] = info
        if not manifest.enabled:
            _log.debug("插件 %s 已禁用，跳过", manifest.id)
            registry.status[manifest.id] = "disabled"
            continue
        candidates[manifest.id] = info

    requested: Optional[set[str]] = None
    if targets is not None:
        requested = set(targets)
        for pid in sorted(requested):
            if pid not in candidates:
                info = by_id.get(pid)
                if info is not None and info.manifest is not None:
                    raise RuntimeError(f"插件 {pid} 已禁用，无法加载")
                raise RuntimeError(f"插件 {pid} 未找到或不可用")

    # 先判定静态依赖问题（缺失 / 版本 / 被依赖插件禁用），再传播给依赖方。
    blocked: dict[str, str] = {}
    for pid, info in candidates.items():
        manifest = info.manifest
        assert manifest is not None
        for dep_id, spec in manifest.requires.items():
            dep = by_id.get(dep_id)
            if dep is None or dep.manifest is None:
                blocked[pid] = f"缺少依赖 {dep_id}"
                break
            if not satisfies_version(dep.manifest.version, spec):
                blocked[pid] = (
                    f"依赖 {dep_id} 版本 {dep.manifest.version} 不满足 {spec}")
                break
            if not dep.enabled:
                blocked[pid] = f"依赖 {dep_id} 已禁用"
                break
    _propagate_blocked(candidates, blocked)

    active_set = (_closure(candidates, requested) if requested is not None
                  else set(candidates))
    scoped_blocked = {pid: reason for pid, reason in blocked.items()
                      if pid in active_set}
    if view.strict and scoped_blocked:
        pid = sorted(scoped_blocked)[0]
        raise RuntimeError(f"插件 {pid} 依赖不可用：{scoped_blocked[pid]}")

    for pid, reason in scoped_blocked.items():
        registry.status[pid] = f"error: {reason}"
        _warn(f"插件 {pid} 未加载：{reason}")

    scoped = {pid: candidates[pid] for pid in active_set}
    order, cyclic = _activation_order(scoped, scoped_blocked)
    if view.strict and cyclic:
        raise RuntimeError("插件依赖存在循环")
    for pid in cyclic:
        registry.status[pid] = "error: 插件依赖存在循环或依赖不可用"
        _warn(f"插件 {pid} 未加载：依赖存在循环")

    active = set(order)
    for pid in order:
        info = candidates[pid]
        manifest = info.manifest
        root = info.root
        assert manifest is not None and root is not None

        dep_failed = [d for d in manifest.requires if d not in active]
        if dep_failed:
            reason = f"依赖 {dep_failed[0]} 未加载"
            registry.status[pid] = f"error: {reason}"
            active.discard(pid)
            _warn(f"插件 {pid} 跳过：{reason}")
            continue

        try:
            if info.deps_missing and view.strict:
                raise _Skip("依赖缺失：" + "; ".join(info.deps_missing))

            if not view.is_trusted(info):
                if not ask_user(manifest.id, manifest, root,
                                not info.deps_missing, hash_=info.digest):
                    _warn(f"插件 {manifest.id} 未信任，跳过")
                    registry.status[manifest.id] = "untrusted"
                    active.discard(pid)
                    continue
                view.mark_trusted(info)

            _register(manifest, root, registry, session=session)
            overlay_n = _merge_overlay(manifest.id, view.paths.data_dir,
                                       registry)
            registry.status[manifest.id] = "ok"
            _log.debug(
                "插件 %s 已加载（声明 %d 条 + 本地覆盖 %d 件：%s）",
                manifest.id, len(manifest.declarations), overlay_n,
                ", ".join(f"{d.kind}={d.label}"
                          for d in manifest.declarations) or "-",
            )

            if info.deps_missing:
                _warn(f"插件 {manifest.id} 依赖缺失（已忽略）："
                      + "; ".join(info.deps_missing))

        except _Skip as e:
            _warn(f"插件 {info.entry.name} 跳过：{e}")
            registry.status[manifest.id] = f"skip: {e}"
            active.discard(pid)
        except Exception as e:
            _warn(f"插件 {info.entry.name} 加载失败：{_fmt(e)}")
            _log.debug("插件 %s 加载异常", info.entry.name, exc_info=True)
            registry.status[manifest.id] = f"error: {e}"
            active.discard(pid)
            if view.strict:
                raise

    return registry


def activate_plugin(view: PluginView, plugin_id: str,
                    session: Optional["Session"] = None) -> PluginRegistry:
    """按需激活单个插件及其依赖闭包；未成功则抛出原因。"""
    registry = load_plugins(view, targets={plugin_id}, session=session)
    state = registry.status.get(plugin_id, "")
    if state != "ok":
        raise RuntimeError(f"插件 {plugin_id} 未加载：{state or '未知原因'}")
    return registry


def _closure(candidates: dict[str, PluginInfo],
             roots: set[str]) -> set[str]:
    """目标插件及其 ``requires`` 依赖闭包。"""
    out: set[str] = set()
    stack = list(roots)
    while stack:
        pid = stack.pop()
        if pid in out or pid not in candidates:
            continue
        out.add(pid)
        manifest = candidates[pid].manifest
        if manifest is not None:
            stack.extend(manifest.requires)
    return out


def _propagate_blocked(candidates: dict[str, PluginInfo],
                       blocked: dict[str, str]) -> None:
    """被依赖方不可用时，依赖它的插件一并阻塞（直到不再变化）。"""
    changed = True
    while changed:
        changed = False
        for pid, info in candidates.items():
            if pid in blocked or info.manifest is None:
                continue
            for dep_id in info.manifest.requires:
                if dep_id in blocked:
                    blocked[pid] = f"依赖 {dep_id} 不可用"
                    changed = True
                    break


def _activation_order(candidates: dict[str, PluginInfo],
                      blocked: dict[str, str]
                      ) -> tuple[list[str], list[str]]:
    """依赖拓扑序与剩余节点；剩余节点在环上或依赖环，均不激活。

    同层按 ``(priority, id)`` 决定先后。
    """
    nodes = {pid: info for pid, info in candidates.items()
             if pid not in blocked}
    indegree = {
        pid: sum(1 for d in info.manifest.requires if d in nodes)
        for pid, info in nodes.items()
        if info.manifest is not None
    }
    dependents: dict[str, list[str]] = {pid: [] for pid in nodes}
    for pid, info in nodes.items():
        assert info.manifest is not None
        for dep_id in info.manifest.requires:
            if dep_id in nodes:
                dependents[dep_id].append(pid)
    ready = sorted(
        (pid for pid, deg in indegree.items() if deg == 0),
        key=lambda pid: (nodes[pid].priority, pid))
    out: list[str] = []
    while ready:
        pid = ready.pop(0)
        out.append(pid)
        for child in dependents[pid]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
        ready.sort(key=lambda p: (nodes[p].priority, p))
    dead = sorted(pid for pid in nodes if pid not in set(out))
    return out, dead


# --------------------------------------------------------------------------- #
# 注册
# --------------------------------------------------------------------------- #

def _register(manifest: PluginManifest, root: PluginRoot,
              registry: PluginRegistry, *,
              session: Optional["Session"] = None) -> None:
    """把声明列表登记进贡献表 —— 类别表驱动，**一条循环覆盖全部类别**。

    需要运行时注册表的贡献（origin / runner）先写入 Session，失败时回滚，
    再统一提交贡献表，避免半登记状态。
    """
    ns = manifest.id
    expanded = []
    for decl in manifest.declarations:
        spec = KIND_SPECS.get(decl.kind)
        if spec is None:               # parse_provides 已拦，防御性兜底
            raise RuntimeError(f"未知贡献类别：{decl.kind!r}")
        expanded.extend(spec.expand(decl, root, ns))
    seen: set[tuple[str, object]] = set()
    for contrib in expanded:
        if contrib.kind not in UNIQUE_KINDS:
            continue
        key = (contrib.kind, contrib.ident)
        if key in seen or registry.contributions.domain(contrib.kind).has(
                contrib.ident):
            raise RuntimeError(
                f"{contrib.kind} 贡献重复：{contrib.ident.qualified}")
        seen.add(key)
    added = None
    if session is not None:
        added = _register_resources(session, ns, expanded)
    try:
        for contrib in expanded:
            registry.contributions.contribute(
                contrib.kind, contrib.ident, contrib.data, name=contrib.name,
                description=contrib.description, source=contrib.source,
                extra=contrib.extra)
    except Exception:
        if added is not None:
            _rollback_resources(session, ns, added)
        raise
    registry.manifests[ns] = manifest
    registry.roots[ns] = root


def _register_resources(session: "Session", ns: str,
                        contributions: list) -> tuple:
    """把插件的 origin / runner 登记进 Session 的 URI 注册表，返回回滚句柄。"""
    origins = [c for c in contributions if c.kind == KIND_ORIGIN]
    runners = [c for c in contributions if c.kind == KIND_RUNNER]
    if not origins and not runners:
        return None
    from lectora.components.resource.component import UriRegistryComponent

    uri_registry = session.get[UriRegistryComponent]()
    added_origins: list[str] = []
    added_runners: list[tuple[str, str]] = []
    try:
        for contrib in origins:
            if uri_registry.register_origin(
                    contrib.ident.name, contrib.data, owner=ns):
                added_origins.append(contrib.ident.name)
        for contrib in runners:
            for origin_type in contrib.extra.get("origins") or []:
                if origin_type not in uri_registry.origins:
                    raise RuntimeError(
                        f"runner {contrib.ident.name} 指向未知 origin {origin_type}")
                if uri_registry.register(
                        contrib.ident.name, origin_type, contrib.data,
                        owner=ns, replace=False):
                    added_runners.append((contrib.ident.name, origin_type))
    except Exception:
        _rollback_resources(session, ns,
                            (uri_registry, added_origins, added_runners))
        raise
    return (uri_registry, added_origins, added_runners)


def _rollback_resources(session: "Session", ns: str, added: tuple) -> None:
    uri_registry, added_origins, added_runners = added
    for runner_name, origin_type in added_runners:
        uri_registry.unregister(runner_name, origin_type, owner=ns)
    for origin_name in added_origins:
        uri_registry.unregister_origin(origin_name, owner=ns)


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


__all__ = ["load_plugins", "activate_plugin"]
