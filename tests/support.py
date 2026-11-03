# -*- coding: utf-8 -*-
"""测试侧的 Session 构造辅助。

``Session`` 只接收引导期事实（``Boot``）与组件参数；原来直接传
``AppConfig`` / ``args`` 的写法统一走这里，避免每个测试重复拆 -D / -c。
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from src.config import AppConfig, load_app_config
from src.config.component import ConfigParams
from src.core.bootstrap import Boot, ComponentParams
from src.core.session import Session


def _split(root: str | Path, overrides: dict[str, str] | None, *,
           config_file: str | None) -> tuple[Boot, dict[str, str]]:
    """把混合 overrides 拆成（Boot, 剩余 -c 键）。"""
    values = dict(overrides or {})
    boot = Boot(
        default_root=Path(root),
        root=values.pop("root", None),
        data=values.pop("data", None),
        type_mode=values.pop("type.mode", None),
        type_strict=values.pop("type.strict", None),
        config_fail_fast=values.pop("config.fail-fast", None),
        config_file=config_file or values.pop("config.file", None),
    )
    return boot, values


def make_boot(root: str | Path, overrides: dict[str, str] | None = None, *,
              config_file: str | None = None) -> Boot:
    """引导期事实（引导键从混合 overrides 里拆出）。"""
    return _split(root, overrides, config_file=config_file)[0]


def make_config(root: str | Path | None = None,
                overrides: dict[str, str] | None = None, *,
                config_file: str | None = None) -> AppConfig:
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
                      args: argparse.Namespace | None = None) -> Session:
    """按 ``make_config`` 的测试元数据重建 Session。"""
    boot = getattr(config, "boot")
    overrides = getattr(config, "overrides", {})
    params = ComponentParams()
    params.config = ConfigParams(overrides=dict(overrides),
                                 enable_logging=enable_logging)
    session = Session(boot, params)
    if args is not None:
        session.set_args(args)
    return session


def make_session(root: str | Path, overrides: dict[str, str] | None = None, *,
                 config_file: str | None = None,
                 enable_logging: bool = False,
                 args: argparse.Namespace | None = None) -> Session:
    """组装 Boot + ComponentParams 并建 Session。"""
    boot, remaining = _split(root, overrides, config_file=config_file)
    params = ComponentParams()
    params.config = ConfigParams(overrides=remaining,
                                 enable_logging=enable_logging)
    session = Session(boot, params)
    if args is not None:
        session.set_args(args)
    return session


__all__: list[Any] = ["make_boot", "make_config", "make_session",
                      "make_session_from"]
