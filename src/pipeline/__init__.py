# -*- coding: utf-8 -*-
"""pipeline：装配、执行、源更新、导出。

统一封装原 ``src/source`` + ``src/export`` 两个包。
"""
from .export import export, plan_groups
from .naming import (DEFAULT_CONFIG, auto_name, chain_label, safe_name,
                     total_items)
from .source import (download_source, ensure_root_index, update_sources,
                     write_index_if_missing)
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
    "safe_name", "auto_name", "chain_label",
]