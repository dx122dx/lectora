# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""测试侧的 Session 构造辅助。

``Session`` 只接收引导期事实（``Boot``）与组件参数；测试统一走这里构造，
避免各自重复拆 -D / -c。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from lectora.components.cli.component import CliComponent
from lectora.components.config import AppConfig, load_app_config
from lectora.components.config.component import ConfigComponent
from lectora.components.resource.component import UriRegistryComponent
from lectora.core.bootstrap import BOOT_KEYS, Boot, load_boot
from lectora.core.session import Session


def _split(root: str | Path, overrides: dict[str, str] | None, *,
           config_file: str | Path | None) -> tuple[Boot, dict[str, str]]:
    """把混合 overrides 拆成（Boot, 剩余 -c 键）。"""
    values = dict(overrides or {})
    defines = {key: values.pop(key) for key in BOOT_KEYS if key in values}
    if config_file is not None:
        defines["config.file"] = str(config_file)
    return load_boot(defines, default_root=Path(root)), values


def make_boot(root: str | Path, overrides: dict[str, str] | None = None, *,
              config_file: str | Path | None = None) -> Boot:
    """引导期事实（引导键从混合 overrides 里拆出）。"""
    return _split(root, overrides, config_file=config_file)[0]


def make_config(root: str | Path | None = None,
                overrides: dict[str, str] | None = None, *,
                config_file: str | Path | None = None) -> AppConfig:
    """按引导期事实装载配置（测试的默认配置入口）。

    附带 ``boot`` / ``overrides`` 两个**测试元数据**属性：测试常把同一个
    ``AppConfig`` 交给多次 Session 构造，重建时需要原始引导期与 -c 键。
    """
    boot, remaining = _split(root if root is not None else Path.cwd(),
                             overrides, config_file=config_file)
    cfg = load_app_config(boot, overrides=remaining)
    setattr(cfg, "boot", boot)
    setattr(cfg, "overrides", remaining)
    return cfg


def make_session_from(config: AppConfig, *, enable_logging: bool = False,
                      ) -> Session:
    """按 ``make_config`` 的测试元数据重建 Session。"""
    boot = getattr(config, "boot")
    overrides = getattr(config, "overrides", {})
    sess = Session(boot)
    sess.register[ConfigComponent](
        ConfigComponent.Params(overrides=dict(overrides),
                               enable_logging=enable_logging))
    sess.register[CliComponent]()
    return sess


def make_task_policy(root: str | Path | None = None, **overrides: Any) -> Any:
    """按配置默认值构造任务策略，可选覆盖若干字段。

    默认值唯一来源是 ``components.config.FIELDS``，所以走 ``make_config``
    而不是在测试里另抄一份数字。
    """
    from dataclasses import replace

    from lectora.components.task import task_policy_from_config

    policy = task_policy_from_config(make_config(root=root))
    return replace(policy, **overrides) if overrides else policy


def make_registry(*, builtin: bool = True) -> Any:
    """构造并绑定当前会话的 URI 注册表。

    生产侧由 ``UriRegistryComponent`` 装配并自动绑定；测试里直接构造的注册表
    需要显式绑定，鉴权点才拿得到安全域。``builtin=False`` 用于「没有任何
    runner」的用例。
    """
    from lectora.components.resource.uri import UriRegistry

    registry = UriRegistry()
    if builtin:
        from lectora.components.resource.runners import register_builtin_runners

        register_builtin_runners(registry)
    registry.bind(Session.current())
    return registry


def make_library(config: AppConfig, **kwargs: Any) -> Any:
    """构造 ``Library``：显式传入当前会话的 URI 注册表。

    生产侧由 ``LibraryComponent`` 装配同一个依赖；测试里没有装配方，这里补上，
    避免 ``Library`` 回头查全局会话。
    """
    from lectora.components.content.library import Library

    return Library(config,
                   uri_registry=Session.current().get[UriRegistryComponent](),
                   **kwargs)


def make_session(root: str | Path, overrides: dict[str, str] | None = None, *,
                 config_file: str | None = None,
                 enable_logging: bool = False) -> Session:
    """组装 Boot 并建 Session（显式注册入口组件，依赖自动拉起）。"""
    boot, remaining = _split(root, overrides, config_file=config_file)
    sess = Session(boot)
    sess.register[ConfigComponent](
        ConfigComponent.Params(overrides=remaining,
                               enable_logging=enable_logging))
    sess.register[CliComponent]()
    return sess


def find_node(cli: Any, *names: str) -> Any:
    """沿命令名路径取节点（测试直调节点用，等价于 argparse 的逐级下钻）。"""
    node = cli
    for name in names:
        node = next(n for n in node.children if n.name == name)
    return node


__all__: list[Any] = ["find_node", "make_boot", "make_config", "make_library",
                      "make_registry", "make_session", "make_session_from",
                      "make_task_policy"]
