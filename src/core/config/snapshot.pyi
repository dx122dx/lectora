# 由 tools/gen_snapshot_stub.py 生成，勿手改。
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional


class ConfigSnapshot:
    content: Path
    assets: Path
    sources: list[Path]
    export_config: list[Path]
    overrides: Path
    plugins: Path
    plugin: PluginNode
    log: LogNode
    server: ServerNode
    export: ExportNode
    tasks: TasksNode
    type: TypeNode


class PluginNode:
    enabled: bool
    trusted: bool
    strict: bool
    sandbox: PluginSandboxNode


class PluginSandboxNode:
    enabled: bool
    proxied: dict[str, Any]


class LogNode:
    level: str
    file: Optional[Path]
    stream: str


class ServerNode:
    host: str
    port: int
    auth: ServerAuthNode
    debug: ServerDebugNode


class ServerAuthNode:
    cookie_days: int
    token_ttl: int
    token_max_ttl: int
    groups: dict[str, Any]
    asking_code: ServerAuthAskingCodeNode


class ServerAuthAskingCodeNode:
    length: int
    shown_in_console: bool


class ServerDebugNode:
    enabled: bool
    session_ttl: int
    max_sessions: int
    max_output: int
    exec_timeout: float
    proxied: dict[str, Any]


class ExportNode:
    warm_images: bool


class TasksNode:
    dir: Path
    task_ttl: float
    max_tasks: int
    stale_after: float
    log_limit: int
    product_ttl: float
    web_product_ttl: float
    product_max_size: int
    orphan_grace: float
    sweep_interval: float


class TypeNode:
    mode: str
    strict: bool


def build_snapshot(values: dict[tuple[str, ...], Any]) -> ConfigSnapshot: ...
