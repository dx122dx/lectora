# -*- coding: utf-8 -*-
"""数据源与导出格式：模型、加载与运行期视图。

``session.sources`` / ``session.formats`` 由本域的两个组件提供；
数据源（sources.json）与导出格式（exports.json）的模型与加载也在这里，
配置组件（``lectora.components.config``）不碰这两个域。
"""
from __future__ import annotations

from .contracts import (FormatItem, MethodSpec, PipelineStepRaw, SourceItem,
                        UpdatePolicyItem)
from .errors import FormatConfigError, SourceConfigError
from .io import parse_json_list
from .sources import (SourceInfo, UpdatePolicy, collect_formats, collect_sources,
                      find_format, format_identifier, load_formats,
                      load_sources, normalize_formats, parse_tags,
                      parse_update_policy, source_from_item)
from .views import (FormatCatalog, FormatsComponent, SourceCatalog,
                    SourcesComponent)

__all__ = [
    # 运行期视图与组件
    "SourceCatalog", "FormatCatalog",
    "SourcesComponent", "FormatsComponent",
    # 模型
    "SourceInfo", "UpdatePolicy",
    # 加载
    "source_from_item", "load_sources", "normalize_formats", "load_formats",
    "collect_sources", "collect_formats", "format_identifier", "find_format",
    "parse_tags", "parse_update_policy", "parse_json_list",
    # 错误
    "SourceConfigError", "FormatConfigError",
    # 外部 JSON 文档契约
    "SourceItem", "UpdatePolicyItem", "MethodSpec", "FormatItem",
    "PipelineStepRaw",
]
