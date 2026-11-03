# -*- coding: utf-8 -*-
"""AppConfig：配置值容器（快照 + 诊断）与装载入口。

``root`` / ``data/`` / 配置文件位置属于引导期，由
:class:`~src.core.bootstrap.Boot` 持有；本模块不复制这些值。
装载本身（来源合并 / 键校验 / 适配 / 诊断）由 :mod:`src.config.schema` 完成。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

from ..core.util.config import Problem, render_problems
from ..core.util.errors import ConfigError
from .adapters import to_bool
from .loader import load_config
from .schema import schema

if TYPE_CHECKING:
    from ..core.bootstrap import Boot
    from .schema import ConfigSnapshot


class AppConfig:
    """全应用配置值：快照 + 诊断。

    配置值统一以 ``app_config.snapshot.<路径段>`` 访问（``-`` → ``_``）；
    诊断由 Session 在日志就绪后上报。
    """

    snapshot: "ConfigSnapshot"
    problems: tuple[Problem, ...]

    def __init__(self, snapshot: "ConfigSnapshot",
                 problems: Sequence[Problem] = ()) -> None:
        self.snapshot = snapshot
        self.problems = tuple(problems)


def load_app_config(boot: "Boot", *,
                    overrides: dict[str, str] | None = None) -> AppConfig:
    """按引导期事实装载配置；``overrides`` 只含 ``-c`` 的配置键。"""
    from ..paths.boot import resolve_data_dir, resolve_root

    raw = load_config(config_file=boot.config_file,
                      data_dir=resolve_data_dir(boot))
    problems, snapshot = schema.load(raw, dict(overrides or {}),
                                     root=resolve_root(boot))

    if to_bool(boot.config_fail_fast or "") and problems:
        # 严格模式只说问题本身（不回落、不忽略），一次看全
        raise ConfigError(render_problems(problems, strict=True))
    return AppConfig(snapshot, problems)


__all__ = ["AppConfig", "load_app_config"]
