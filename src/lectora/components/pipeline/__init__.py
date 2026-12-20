# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""pipeline：装配、执行、源更新、导出。

对外名字按需导入（PEP 562）：``import lectora.components.pipeline.guards`` 只拉起
``lectora.components.module.bundle``，不会连带 weasyprint / python-docx / ebooklib 等导出侧依赖。
"""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .export import export, plan_groups
    from .naming import (DEFAULT_CONFIG, chain_label, safe_name, total_items)
    from .source import (download_source, ensure_root_index,
                         write_index_if_missing)
    from .source_update import update_sources
    from .steps import (PipelineFile, build_steps, derive_pipeline_token,
                        load_pipeline_def, load_pipeline_file,
                        required_uri_permissions, run_steps, run_subpipeline,
                        write_pipeline_file)

__all__ = [
    # steps
    "PipelineFile",
    "build_steps", "run_steps",
    "load_pipeline_file", "load_pipeline_def", "write_pipeline_file",
    "required_uri_permissions", "derive_pipeline_token",
    "run_subpipeline",
    # source
    "download_source", "update_sources",
    "write_index_if_missing", "ensure_root_index",
    # export
    "export", "plan_groups",
    # naming
    "DEFAULT_CONFIG", "total_items",
    "safe_name", "chain_label",
]

#: 名字 → 所属子模块。子模块名自身也在这里，``lectora.components.pipeline.steps`` 之类的
#: 属性访问同样走惰性导入。
_ATTRS: dict[str, str] = {
    # steps
    "PipelineFile": "steps", "build_steps": "steps",
    "derive_pipeline_token": "steps", "load_pipeline_def": "steps",
    "load_pipeline_file": "steps", "required_uri_permissions": "steps",
    "run_steps": "steps", "run_subpipeline": "steps",
    "write_pipeline_file": "steps",
    # source
    "download_source": "source", "ensure_root_index": "source",
    "update_sources": "source_update", "write_index_if_missing": "source",
    # export
    "export": "export", "plan_groups": "export",
    # naming
    "DEFAULT_CONFIG": "naming",
    "chain_label": "naming", "safe_name": "naming", "total_items": "naming",
    # 子模块
    "steps": "steps", "source": "source", "source_update": "source_update",
    "export": "export", "naming": "naming", "guards": "guards",
    "overrides": "overrides",
}


def __getattr__(name: str) -> Any:
    """按需导入子模块中的名字（首次访问后写回模块字典）。"""
    submodule = _ATTRS.get(name)
    if submodule is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(f".{submodule}", __name__)
    value = module if submodule == name else getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__) | set(_ATTRS))
