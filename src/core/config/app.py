# -*- coding: utf-8 -*-
"""AppConfig：引导字段 + 配置快照。"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .adapters import to_bool
from .errors import ConfigError, ConfigProblem
from .fields import split_key
from .loader import (_FAIL_FAST_KEY, check_structure, load_config, load_values,
                     render_problems, resolve_data_dir, resolve_root,
                     validate_overrides)
from .snapshot import build_snapshot

if TYPE_CHECKING:
    from .snapshot import ConfigSnapshot


class AppConfig:
    """全应用配置。

    有四样东西：

        ``project_root`` / ``data_dir``  引导字段（必须先于配置确定）
        ``snapshot``                     33 个配置项的唯一存储
        ``problems``                    配置诊断（宽松模式由 Session 告警）

    配置值统一以 ``config.snapshot.<路径段>`` 访问（``-`` → ``_``）。
    """

    project_root: Path
    data_dir: Path
    snapshot: "ConfigSnapshot"
    problems: tuple[ConfigProblem, ...]

    def __init__(
        self,
        *,
        root: str | Path | None = None,
        overrides: dict[str, str] | None = None,
        raw: dict | None = None,
        config_file: str | Path | None = None,
    ) -> None:
        ov: dict[str, str] = dict(overrides or {})
        validate_overrides(ov)

        self.project_root = resolve_root(ov, root)
        self.data_dir = resolve_data_dir(ov, self.project_root)

        config_path = (Path(config_file).expanduser().resolve()
                       if config_file is not None else None)
        problems: list[ConfigProblem] = []
        if raw is None:
            raw = load_config(
                cli_overrides=ov,
                config_file=config_path,
                data_dir=self.data_dir,
                problems=problems,
            )

        strict = to_bool(ov.get(_FAIL_FAST_KEY, ""))
        problems += check_structure(raw, injected=ov)
        values, value_problems = load_values(
            raw, self.project_root, cli_paths={split_key(k) for k in ov})
        problems += value_problems
        self.problems = tuple(problems)
        if strict and problems:
            # 严格模式只说问题本身（不回落、不忽略），一次看全
            raise ConfigError(render_problems(problems, strict=True))
        self.snapshot = build_snapshot(values)

        # 类型检查模式是全局副作用：装配完成后立即生效
        from ...typecheck import apply_config

        apply_config(self.snapshot.type.mode, self.snapshot.type.strict)

    def __repr__(self) -> str:
        return f"AppConfig(root={self.project_root})"


__all__ = ["AppConfig"]
