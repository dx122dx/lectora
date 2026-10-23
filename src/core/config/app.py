# -*- coding: utf-8 -*-
"""AppConfig：配置装配（load_config + 逐字段装配 + 缓存）。"""
from __future__ import annotations

import difflib
from pathlib import Path
from typing import Optional

from dotty_dict import dotty

from .adapters import _coerce, _to_path
from .contracts import ConfigRaw
from .errors import ConfigError
from .fields import (ALL_FIELDS, FIELD_BY_PATH, _MISSING, _lookup_nested,
                     split_key)
from .io import deep_merge, read_json
from .sources import (SourceInfo, find_format, load_formats, load_sources)
from .validation import ASKING_CODE_MAX_LEN, normalize_auth_groups


# =========================================================================== #
# 装配
# =========================================================================== #

def load_config(
    *,
    cli_overrides: Optional[dict[str, str]] = None,
    config_file: Optional[str | Path] = None,
    data_dir: Optional[str | Path] = None,
) -> dict:
    """按优先级加载配置，返回合并后的普通 dict。

    优先级（从低到高）：
        1. ``data_dir/config.json``（仅当 ``config_file`` 未指定时）
        2. ``config_file``（指定时完全替代上一个来源）
        3. ``cli_overrides``（``-cKEY=VALUE`` 形式，字典键支持 ``.`` 嵌套）
    """
    merged: dict = {}

    if config_file is None and data_dir is not None:
        default_cfg = Path(data_dir) / "config.json"
        if default_cfg.is_file():
            merged = deep_merge(merged, read_json(default_cfg))

    if config_file is not None:
        merged = deep_merge(merged, read_json(config_file))

    if cli_overrides:
        d = dotty(merged)
        for k, v in cli_overrides.items():
            d[k] = v
        merged = d.to_dict()

    # 外部文档边界校验（已知键宽容，未知键放行；失败只记录、不改数据）
    from ...typecheck import check_meta
    check_meta(merged, ConfigRaw, where="config.json")

    return merged


# =========================================================================== #
# 特殊 key（引导）
# =========================================================================== #

_ROOT_KEY = "root"
_DATA_KEY = "data"

#: 引导键：只有 ``-D`` 能传（``cli/_reserved.py`` 的剥离阶段就把它们排除在
#: ``-c`` 之外——不认识、交 argparse 报错）。``type.mode`` / ``type.strict``
#: 必须早于 hook 安装点（``src/__init__.py``），取值与 ``typecheck`` 一致。
_BOOT_KEYS = (_ROOT_KEY, _DATA_KEY, "type.mode", "type.strict")


# =========================================================================== #
# AppConfig
# =========================================================================== #

class AppConfig:
    """全应用配置。

    构造流程：
        1. 确定 project_root（root）
        2. 确定 data_dir（data）—— 需要它来定位 data/config.json
        3. ``load_config``：从 data/config.json / --config 读，应用 -c 覆盖
        4. 逐字段 setattr（跳过 root / data，已在 1/2 处理）
    """

    # 动态属性（由 __init__ 填入）
    project_root: Path
    data_dir: Path
    content_dir: Path
    tasks_dir: Path
    tasks_task_ttl: float
    tasks_max_tasks: int
    tasks_stale_after: float
    tasks_log_limit: int
    tasks_product_ttl: float
    tasks_web_product_ttl: float
    tasks_product_max_size: int
    tasks_orphan_grace: float
    tasks_sweep_interval: float
    assets_dir: Path
    sources_files: list[Path]
    export_config_files: list[Path]
    overrides_dir: Path
    plugins_dir: Path
    plugin_enabled: bool
    plugin_trusted: bool
    plugin_strict: bool
    log_level: str
    log_file: Optional[Path]
    log_stream: str
    server_host: str
    server_port: int
    server_auth_cookie_days: int
    server_auth_token_ttl: int
    server_auth_token_max_ttl: int
    server_auth_groups: dict
    server_auth_asking_code_length: int
    server_auth_asking_code_shown_in_console: bool
    export_warm_images: bool
    type_mode: str
    type_strict: bool

    def __init__(
        self,
        *,
        root: str | Path | None = None,
        overrides: Optional[dict[str, str]] = None,
        raw: Optional[dict] = None,
        config_file: str | Path | None = None,
    ) -> None:
        ov: dict[str, str] = dict(overrides or {})

        # 校验 key：接受引导键（只可能来自 -D）与 FIELDS 里的任意 path。
        # 引导键不在「可用」提示里列（CLI 层不剥离 -c 的引导键）。
        all_keys = [".".join(p) for p, _ in ALL_FIELDS]
        hint_keys = [k for k in all_keys if k not in _BOOT_KEYS]
        for k in ov:
            path = split_key(k)
            if not path:
                raise ValueError(
                    f"空的 -c 键：{k!r}"
                    f"（正确形式：-cKEY=VALUE）")
            if len(path) == 1 and path[0] in _BOOT_KEYS:
                continue
            if path not in FIELD_BY_PATH:
                sugg = difflib.get_close_matches(
                    k, hint_keys, n=3, cutoff=0.5)
                hint = (f"；是否想输入：{' 或 '.join(sugg)}"
                        if sugg else "")
                raise ValueError(
                    f"未知的 -c 键：{k}{hint}\n"
                    f"    可用：{', '.join(hint_keys)}")

        self.project_root = self._resolve_root(ov, root)

        self.data_dir = self._resolve_data_dir(ov)

        self._config_file: Optional[Path] = (
            Path(config_file).expanduser().resolve()
            if config_file is not None else None
        )
        if raw is None:
            raw = load_config(
                cli_overrides=ov,
                config_file=self._config_file,
                data_dir=self.data_dir,
            )

        tasks_raw = raw.get("tasks", _MISSING)
        if tasks_raw is not _MISSING and not isinstance(tasks_raw, dict):
            raise ValueError("tasks 必须是对象")

        for path, f in ALL_FIELDS:
            value = _lookup_nested(raw, path)
            if value is _MISSING:
                value = f.default
            try:
                setattr(self, f.name,
                        _coerce(f, value, self.project_root))
            except ValueError as e:
                dotted = ".".join(path)
                raise ValueError(f"-c{dotted} 无效：{e}") from e

        self.server_auth_cookie_days = max(
            0, int(self.server_auth_cookie_days))
        self.server_auth_token_ttl = int(self.server_auth_token_ttl)
        if self.server_auth_token_ttl < 0:
            raise ValueError(
                "server.auth.token-ttl 不能为负：0 = 不过期，"
                "正数 = 单次有效期秒数")
        self.server_auth_token_max_ttl = int(self.server_auth_token_max_ttl)
        if self.server_auth_token_max_ttl < 0:
            raise ValueError(
                "server.auth.token-max-ttl 不能为负：0 = 不限制，"
                "正数 = 续期绝对上限秒数")
        self.server_auth_asking_code_length = int(
            self.server_auth_asking_code_length)
        if self.server_auth_asking_code_length < 0:
            raise ValueError(
                "server.auth.asking-code.length 不能为负："
                "0 = 不使用核对码，正数 = 核对码位数")
        if self.server_auth_asking_code_length > ASKING_CODE_MAX_LEN:
            raise ValueError(
                "server.auth.asking-code.length 过大（上限 "
                f"{ASKING_CODE_MAX_LEN} 位）：核对码要人工手敲，"
                "这个位数不切实际")
        self.server_auth_asking_code_shown_in_console = bool(
            self.server_auth_asking_code_shown_in_console)
        self.server_auth_groups = normalize_auth_groups(self.server_auth_groups)

        for attr, key in (
            ("tasks_task_ttl", "tasks.task-ttl"),
            ("tasks_stale_after", "tasks.stale-after"),
            ("tasks_product_ttl", "tasks.product-ttl"),
            ("tasks_web_product_ttl", "tasks.web-product-ttl"),
            ("tasks_orphan_grace", "tasks.orphan-grace"),
            ("tasks_sweep_interval", "tasks.sweep-interval"),
            ("tasks_max_tasks", "tasks.max-tasks"),
            ("tasks_log_limit", "tasks.log-limit"),
            ("tasks_product_max_size", "tasks.product-max-size"),
        ):
            if getattr(self, attr) < 0:
                raise ValueError(
                    f"-c{key} 无效：不能为负（0 = 不自动执行 / 不限制）")

        # ---- 4.5) 类型检查模式 ----
        from ...typecheck import Mode, apply_config

        try:
            Mode.parse(self.type_mode)
        except ValueError as e:
            raise ValueError(f"-ctype.mode 无效：{e}") from e
        apply_config(self.type_mode, self.type_strict)

        # ---- 5) 缓存 ----
        self._plugin_registry = None
        self._sources: Optional[list[SourceInfo]] = None
        self._sources_error: Optional[ConfigError] = None
        self._formats: Optional[list[dict]] = None
        self._formats_error: Optional[ConfigError] = None
        self._vfs = None

    # ------------------------------------------------------------------ #
    # 引导辅助
    # ------------------------------------------------------------------ #

    def _resolve_root(self, ov: dict, root) -> Path:
        if _ROOT_KEY in ov:
            return _to_path(ov[_ROOT_KEY], Path.cwd(), False)
        if root is not None:
            return _to_path(root, Path.cwd(), False)
        return Path.cwd().expanduser().resolve()

    def _resolve_data_dir(self, ov: dict) -> Path:
        """确定 data_dir 用于定位 data/config.json。

        只接受 ``-Ddata=...`` 与内置默认（**不**从 data/config.json
        里读 data —— 那会形成引导循环）。
        """
        raw = ov.get(_DATA_KEY)
        if raw is not None:
            return _to_path(raw, self.project_root, True)
        return (self.project_root / "data").resolve()

    # ------------------------------------------------------------------ #
    # 工厂
    # ------------------------------------------------------------------ #

    @classmethod
    def from_root(cls, project_root: str | Path) -> "AppConfig":
        return cls(root=project_root)

    @classmethod
    def from_args(cls, args, default_root: str | Path) -> "AppConfig":
        overrides = getattr(args, "config_overrides", None) or {}
        config_file = getattr(args, "config_file", None)
        return cls(root=default_root, overrides=overrides,
                   config_file=config_file)

    # ------------------------------------------------------------------ #
    # 向后兼容
    # ------------------------------------------------------------------ #

    @property
    def paths(self) -> "AppConfig":
        return self

    @property
    def img_cache_dir(self) -> Path:
        """远程图片缓存根目录（K3 后）。"""
        return self.assets_dir / "cache" / "images"

    @property
    def lock_dir(self) -> Path:
        """data/lock/ 目录（K3 后）。"""
        return self.data_dir / "lock"

    @property
    def config_file(self) -> Optional[Path]:
        return self._config_file

    def __repr__(self) -> str:
        return f"AppConfig(root={self.project_root})"

    # ------------------------------------------------------------------ #
    # VFS
    # ------------------------------------------------------------------ #

    @property
    def vfs(self):
        if self._vfs is None:
            from ...content.vfs import VFS
            self._vfs = VFS(self.content_dir)
        return self._vfs

    # ------------------------------------------------------------------ #
    # 插件注册表
    # ------------------------------------------------------------------ #

    @property
    def plugin_registry(self):
        return self._plugin_registry

    @plugin_registry.setter
    def plugin_registry(self, value) -> None:
        self._plugin_registry = value
        self._sources = None
        self._sources_error = None
        self._formats = None
        self._formats_error = None

    # ------------------------------------------------------------------ #
    # sources
    # ------------------------------------------------------------------ #

    def sources(self) -> list[SourceInfo]:
        if self._sources is None:
            base: list[SourceInfo] = []
            try:
                base = load_sources(self.sources_files)
                self._sources_error = None
            except ConfigError as e:
                self._sources_error = e
            if self._plugin_registry is not None:
                base = base + list(self._plugin_registry.sources)
            self._sources = base
        return self._sources

    def sources_error(self) -> Optional[ConfigError]:
        self.sources()
        return self._sources_error

    def require_sources(self) -> list[SourceInfo]:
        err = self.sources_error()
        if err is not None:
            raise err
        return self.sources()

    # ------------------------------------------------------------------ #
    # formats
    # ------------------------------------------------------------------ #

    def formats(self) -> list[dict]:
        if self._formats is None:
            base: list[dict] = []
            try:
                base = load_formats(self.export_config_files)
                self._formats_error = None
            except ConfigError as e:
                self._formats_error = e
            if self._plugin_registry is not None:
                base = base + list(self._plugin_registry.formats)
            self._formats = base
        return self._formats

    def formats_error(self) -> Optional[ConfigError]:
        self.formats()
        return self._formats_error

    def require_formats(self) -> list[dict]:
        err = self.formats_error()
        if err is not None:
            raise err
        return self.formats()

    def find_format(self, name: str) -> Optional[dict]:
        return find_format(self.require_formats(), name)

    # ------------------------------------------------------------------ #
    # 重载
    # ------------------------------------------------------------------ #

    def reload(self) -> None:
        self._sources = None
        self._sources_error = None
        self._formats = None
        self._formats_error = None
        self._vfs = None


__all__ = ["AppConfig", "load_config"]
