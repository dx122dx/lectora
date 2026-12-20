# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
# 由 tools/gen_schema_stub.py 生成，勿手改。
from __future__ import annotations

from pathlib import Path
from typing import Any, Final, Optional

from lectora.utils.config import ConfigSchema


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


class LogNode:
    level: str
    file: Optional[Path]
    stream: str


class ServerNode:
    host: str
    port: int
    auth: ServerAuthNode


class ServerAuthNode:
    cookie_days: int
    token_ttl: int
    token_max_ttl: int
    groups: dict[str, Any]
    asking_code: ServerAuthAskingCodeNode


class ServerAuthAskingCodeNode:
    length: int
    shown_in_console: bool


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
    check: TypeCheckNode
    strict: bool


class TypeCheckNode:
    max_rate: int
    bucket_capacity: int
    bucket_ttl: int
    report_interval: int


schema: Final[ConfigSchema[ConfigSnapshot]]
