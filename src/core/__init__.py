# -*- coding: utf-8 -*-
"""核心基础设施：错误类型、标识符、配置、HTTP、进度、重试、契约。

P3 后 VFS 实现已迁至 ``src.content.vfs``——本模块不再 re-export。
URI 相关在 ``src.resource.uri``。
"""
from . import types as bundle_registry
from .app_context import (AppContext, AppContextError, app_context,
                          install_app_context, reset_app_context)
from .config import (ALL_FIELDS, FIELD_BY_NAME, FIELD_BY_PATH, FIELDS,
                     AppConfig, ConfigError, Field, FormatConfigError,
                     SourceConfigError, SourceInfo, find_format,
                     format_identifier, load_config, load_formats,
                     load_sources, normalize_formats, parse_json_list,
                     read_json, read_text_smart, source_from_item, split_key,
                     write_json_atomic)
from .console import (NullSink, Progress, ProgressSink, RichHub, RichSink,
                      ScopedSink, Stage, as_sink, default_sink, get_rich_hub,
                      require_rich_hub, rich_available, stage)
from .http import HttpHelper, default_http
from .identifier import BUILTIN_NAMESPACE, Identifier, IdentifierError
from .identifier import resolve as resolve_identifier
from .identifier import same_identifier
from .retry import RetryPolicy
from .retry import from_dict as retry_from_dict
from .retry import resolve as retry_resolve
from .types import (Bundle, BundleGroup, BundleManifest, BundleMeta,
                    Chapter, ExportItem, ExportTarget, Node, PlaceholderRunner)
from ..typecheck import is_meta, meta_errors

__all__ = [
    # app context（进程级环境；不含身份）
    "AppContext", "AppContextError",
    "app_context", "install_app_context", "reset_app_context",
    # contracts
    "Bundle", "BundleGroup",
    "Chapter", "Node", "ExportItem",
    "PlaceholderRunner",
    # 开放形态契约 + 已知键宽容校验
    "BundleMeta", "ExportTarget", "is_meta", "meta_errors",
    # bundles
    "BundleManifest", "bundle_registry",
    # config
    "ConfigError", "SourceConfigError", "FormatConfigError",
    "AppConfig", "Field", "FIELDS", "ALL_FIELDS",
    "FIELD_BY_PATH", "FIELD_BY_NAME", "split_key",
    "SourceInfo", "source_from_item",
    "load_sources", "normalize_formats", "load_formats",
    "format_identifier", "find_format",
    "read_json", "write_json_atomic", "load_config",
    "read_text_smart", "parse_json_list",
    # identifier
    "Identifier", "IdentifierError", "resolve_identifier", "same_identifier",
    "BUILTIN_NAMESPACE",
    # http
    "HttpHelper", "default_http",
    # console
    "Progress", "ProgressSink", "Stage", "ScopedSink", "stage",
    "NullSink", "as_sink", "default_sink",
    "RichHub", "RichSink", "get_rich_hub", "require_rich_hub",
    "rich_available",
    # retry
    "RetryPolicy", "retry_from_dict", "retry_resolve",
]