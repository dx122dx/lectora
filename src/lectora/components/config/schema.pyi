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
