# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件加载：把视图里已信任的插件代码导入并登记贡献。

发现 / 指纹 / 信任判定都在 ``plugin.view`` —— 这里只做「代码加载 + 登记」，
拿的是同一份 :class:`PluginView`，不重新扫盘、不重算指纹。

单插件失败不影响其他插件；``view.strict=True`` 时立即抛出。
"""
from __future__ import annotations

from pathlib import Path

from lectora.utils.console import get_logger
from .kinds import KIND_SPECS
from .manifest import PluginManifest
from .overlay import load_overlay
from .registry import PluginRegistry
from .root import PluginRoot
from .trust import ask_user
from .view import PluginView

_log = get_logger("plugin.loader")


class _Skip(Exception):
    """插件被跳过（非错误，例如未信任）。"""


def load_plugins(view: PluginView) -> PluginRegistry:
    """加载 ``view`` 里可用的插件，返回贡献聚合注册表。"""
    registry = PluginRegistry(view=view)

    for info in view.infos():
        entry = info.entry
        manifest = info.manifest
        root = info.root
        if info.parse_error or manifest is None or root is None:
            _warn(f"插件 {entry.name} 解析失败：{info.parse_error}")
            registry.status[info.id] = f"error: {info.parse_error}"
            if view.strict:
                raise RuntimeError(info.parse_error)
            continue
        if not manifest.enabled:
            _log.debug("插件 %s 已禁用，跳过", manifest.id)
            continue

        try:
            if info.deps_missing and view.strict:
                raise _Skip("依赖缺失：" + "; ".join(info.deps_missing))

            if not view.is_trusted(info):
                if not ask_user(manifest.id, manifest, root,
                                not info.deps_missing, hash_=info.digest):
                    _warn(f"插件 {manifest.id} 未信任，跳过")
                    registry.status[manifest.id] = "untrusted"
                    continue
                view.mark_trusted(info)

            _register(manifest, root, registry)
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
            _warn(f"插件 {entry.name} 跳过：{e}")
            registry.status[manifest.id] = f"skip: {e}"
        except Exception as e:
            _warn(f"插件 {entry.name} 加载失败：{_fmt(e)}")
            _log.debug("插件 %s 加载异常", entry.name, exc_info=True)
            registry.status[manifest.id] = f"error: {e}"
            if view.strict:
                raise

    return registry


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


__all__ = ["load_plugins"]
