# -*- coding: utf-8 -*-
"""AppConfig：配置值容器（快照 + 诊断）与装载入口。

``root`` / ``data/`` / 配置文件位置属于引导期，由 :class:`~src.core.bootstrap.Boot`
持有；本模块不复制这些值。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Sequence

from ..core.util.errors import ConfigError
from .adapters import to_bool
from .errors import ConfigProblem
from .fields import split_key
from .loader import (check_structure, load_config, load_values,
                     render_problems, validate_overrides)
from .snapshot import build_snapshot

if TYPE_CHECKING:
    from ..core.bootstrap import Boot
    from .snapshot import ConfigSnapshot


class AppConfig:
    """全应用配置值：33 个配置项的快照 + 诊断。

    配置值统一以 ``config.snapshot.<路径段>`` 访问（``-`` → ``_``）；
    诊断由 Session 在日志就绪后上报。
    """

    snapshot: "ConfigSnapshot"
    problems: tuple[ConfigProblem, ...]

    def __init__(self, values: dict[tuple[str, ...], Any],
                 problems: Sequence[ConfigProblem] = ()) -> None:
        self.snapshot = build_snapshot(values)
        self.problems = tuple(problems)


def load_app_config(boot: "Boot", *,
                    overrides: dict[str, str] | None = None) -> AppConfig:
    """按引导期事实装载配置；``overrides`` 只含 ``-c`` 的配置键。"""
    from ..paths.boot import resolve_data_dir, resolve_root

    ov = dict(overrides or {})
    validate_overrides(ov)

    problems: list[ConfigProblem] = []
    raw = load_config(
        cli_overrides=ov,
        config_file=boot.config_file,
        data_dir=resolve_data_dir(boot),
        problems=problems,
    )
    problems += check_structure(raw, injected=ov)
    values, value_problems = load_values(
        raw, resolve_root(boot), cli_paths={split_key(k) for k in ov})
    problems += value_problems

    if to_bool(boot.config_fail_fast or "") and problems:
        # 严格模式只说问题本身（不回落、不忽略），一次看全
        raise ConfigError(render_problems(problems, strict=True))
    return AppConfig(values, problems)


__all__ = ["AppConfig", "load_app_config"]
