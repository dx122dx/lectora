# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件加载：依赖解析 → 信任 → hooks.init → 按 Kind 展开并登记贡献。

发现 / 指纹 / 信任判定都在 ``plugin.view``；声明校验与展开在信任之后、以
Session 的 ``ContributionsComponent`` 为注册目标。每个插件在归属作用域事务内
执行，任一环节失败回滚它新增/覆盖的 Kind、记录与 URI 资源。
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Optional


from lectora.utils.console import get_logger
from .declarations import (PluginContributionSource, expand_provides)
from .manifest import PluginManifest, satisfies_version
from .overlay import load_overlay
from .registry import PluginRegistry
from .root import PluginRoot
from .trust import ask_user
from .view import PluginInfo, PluginView

if TYPE_CHECKING:
    from lectora.components.contribution.registry import Contributions
    from lectora.core.session import Session

_log = get_logger("plugin.loader")


class _Skip(Exception):
    """插件被跳过（非错误，例如未信任）。"""


def _contributions_for(session: Optional["Session"],
                       contributions: Optional["Contributions"]
                       ) -> "Contributions":
    if contributions is not None:
        return contributions
    if session is not None:
        from lectora.components.contribution.component import \
            ContributionsComponent

        return session.get[ContributionsComponent]()
    from lectora.components.contribution.builtins import register_builtin_kinds
    from lectora.components.contribution.registry import Contributions

    fallback = Contributions()
    register_builtin_kinds(fallback)
    return fallback


def load_plugins(view: PluginView, *,
                 targets: Optional[Iterable[str]] = None,
                 session: Optional["Session"] = None,
                 contributions: Optional["Contributions"] = None
                 ) -> PluginRegistry:
    """加载 ``view`` 里可用的插件，返回插件诊断注册表。

    ``targets`` 给定时只激活这些插件及其依赖闭包；其他插件既不导入也不询问信任。
    """
    reg = _contributions_for(session, contributions)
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

        if reg.is_committed(manifest.id):
            registry.manifests[manifest.id] = manifest
            registry.roots[manifest.id] = root
            registry.status[manifest.id] = "ok"
            continue

        try:
            if info.deps_missing and view.strict:
                raise _Skip("依赖缺失：" + "; ".join(info.deps_missing))

            if not view.is_trusted(info):
                if not ask_user(manifest.id, manifest, root,
                                not info.deps_missing, hash_=info.digest,
                                contributions=reg):
                    _warn(f"插件 {manifest.id} 未信任，跳过")
                    registry.status[manifest.id] = "untrusted"
                    active.discard(pid)
                    continue
                view.mark_trusted(info)

            overlay = load_overlay(view.paths.data_dir, manifest.id,
                                   contributions=reg)
            source = PluginContributionSource(root)
            with reg.transaction(manifest.id):
                expanded_n = _register(
                    manifest, root, registry, contributions=reg,
                    source=source, session=session, overlay=overlay)
            overlay_n = len(overlay)
            registry.status[manifest.id] = "ok"
            _log.debug(
                "插件 %s 已加载（贡献 %d 条 + 本地覆盖 %d 件：提供键 %s）",
                manifest.id, expanded_n, overlay_n,
                ", ".join(str(k) for k in manifest.provides) or "-",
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
                    session: Optional["Session"] = None,
                    *, contributions: Optional["Contributions"] = None
                    ) -> PluginRegistry:
    """按需激活单个插件及其依赖闭包；未成功则抛出原因。"""
    registry = load_plugins(view, targets={plugin_id}, session=session,
                            contributions=contributions)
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

def _run_hooks(manifest: PluginManifest,
               source: PluginContributionSource) -> None:
    """执行当前封闭名单里声明了的钩子（目前只有 ``init``）。"""
    ref = manifest.hooks.get("init")
    if not ref:
        return
    fn = source.import_ref(ref, "hooks.init", "初始化脚本")
    if not callable(fn):
        raise RuntimeError(f"初始化脚本 hooks.init（{ref}）不可调用")
    fn()


def _register(manifest: PluginManifest, root: PluginRoot,
              registry: PluginRegistry, *,
              contributions: "Contributions",
              source: PluginContributionSource,
              session: Optional["Session"] = None,
              overlay: Iterable = ()) -> int:
    """在插件作用域内执行 init、展开声明、合并覆盖层并登记。"""
    ns = manifest.id
    _run_hooks(manifest, source)
    expanded = expand_provides(
        manifest.provides, contributions=contributions, source=source,
        ns=ns, where="provides")
    seen: set[tuple[object, object]] = set()
    for contrib in expanded:
        if not contributions.resolve_kind(contrib.kind).unique:
            continue
        key = (contrib.kind, contrib.ident)
        if key in seen or contributions.has(contrib.kind, contrib.ident):
            raise RuntimeError(
                f"{contrib.kind.qualified} 贡献重复：{contrib.ident.qualified}")
        seen.add(key)
    added = None
    if session is not None:
        added = _register_resources(session, ns, expanded)
    try:
        overlay_items = list(overlay)
        for contrib in [*expanded, *overlay_items]:
            contributions.contribute(
                contrib.kind, contrib.ident, contrib.data, name=contrib.name,
                description=contrib.description, source=contrib.source,
                extra=contrib.extra)
    except Exception:
        if added is not None:
            assert session is not None
            _rollback_resources(session, ns, added)
        raise
    registry.manifests[ns] = manifest
    registry.roots[ns] = root
    return len(expanded)


def _register_resources(session: "Session", ns: str,
                        contributions: list) -> tuple | None:
    """把插件的 origin / runner 登记进 Session 的 URI 注册表，返回回滚句柄。"""
    from lectora.components.resource.kinds import ORIGIN_KIND, RUNNER_KIND

    origins = [c for c in contributions if c.kind == ORIGIN_KIND.id]
    runners = [c for c in contributions if c.kind == RUNNER_KIND.id]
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
                   contributions: "Contributions") -> int:
    """把本地覆盖层合并进登记表，返回合并件数（在插件作用域事务内）。"""
    contributors = load_overlay(data_dir, ns, contributions=contributions)
    with contributions.transaction(ns):
        for c in contributors:
            contributions.contribute(
                c.kind, c.ident, c.data, name=c.name,
                description=c.description, source=c.source)
    return len(contributors)


def _warn(msg: str) -> None:
    _log.warning("  %s", msg)


def _fmt(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


__all__ = ["load_plugins", "activate_plugin"]
