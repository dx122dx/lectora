# -*- coding: utf-8 -*-
"""全应用配置：字段元数据 + 装载 + 快照 + 数据源/导出格式模型。

子模块分工：
    fields.py       Field 元数据、FIELDS 嵌套表、扁平索引
    adapters.py     原始值 → Python 值（path / path_list / json / 标量）
    validation.py   取值校验（权限组等）
    io.py           JSON 读写与通用解码
    contracts.py    外部 JSON 文档契约（TypedDict）
    sources.py      数据源与导出格式模型
    loader.py       来源合并、引导键、``-c`` 键校验、原始值 → 字段值
    snapshot.py     配置快照构建（路径 → 嵌套命名空间）
    app.py          AppConfig：引导字段 + snapshot

FIELDS 用**嵌套字典**表达层级（结构即层级）：::

    FIELDS = {"plugin": {"trusted": Field(...)}}

每个叶子是一个 ``Field``，只描述该配置项的元数据（类型 / 默认值…）。
``ALL_FIELDS`` 是预计算的 ``((key_path, Field), ...)`` 扁平视图；字段 id
由路径派生（``".".join(path)``），快照里的属性名由路径段 ``-`` → ``_`` 派生。

引导键（不在 FIELDS 里，只能经 ``-D`` 传入；见 docs/config.md）：
    - ``root``：项目根目录
    - ``data``：data 目录（要在它确定后才能找到 ``data/config.json``）
    - ``type.mode`` / ``type.strict``：必须早于 src 子模块加载与 hook 安装

配置优先级（见 docs/config.md）：
    -cKEY=VALUE  >  --config FILE  >  data/config.json  >  内置默认
                     ↑ 存在时忽略 data/config.json

目录：
    data/config.json              默认配置
    data/sources.json             数据源
    data/exports.json             导出格式
    data/lock/plugin-lock.json    插件信任
    data/lock/pipeline-*.json     placeholder pipeline
    data/lock/sources-lock.json   源更新状态（上次成功 / 尝试 / 连续失败）
    data/plugins/<ns>/config.json           插件配置（plugins config get/set）
    data/plugins/<ns>/contributions.json    本地贡献声明（脚本追加的数据型条目）
    assets/cache/images/          远程图片缓存
    assets/local/sources/         每源数据（constants 等）
    assets/local/plugins/         插件级运行期数据（域名缓存等，可重建）
    assets/local/modules/         模块级数据（分包缓存等）

落盘判据 —— **data vs assets**：
    data   只由**主体**（本进程）管理，是明确的、重要的、**不可重建**的文件
           （配置、贡献声明、信任表）；丢了就是丢了。
    assets 由缓存 / 插件 / 模块多方管理的资源，可能较大但非必须（删了可重建）。
按这条判据选落点：**用户意图放 data，运行期产物放 assets**。
"""
from __future__ import annotations

from .app import AppConfig
from .contracts import (AuthGroupSpec, FormatItem, MethodSpec,
                        PipelineStepDef, SourceItem, UpdatePolicyItem)
from .errors import (ConfigAdaptFallback, ConfigError, ConfigProblem,
                     FormatConfigError, SourceConfigError)
from .fields import (ALL_FIELDS, FIELD_BY_PATH, FIELDS, Field, split_key)
from .io import (deep_merge, parse_json_list, read_json, read_text_smart,
                 write_json_atomic)
from .loader import (_BOOT_KEYS, load_config, render_problems,
                     report_problems)
from .sources import (SourceInfo, UpdatePolicy, collect_formats,
                      collect_sources, find_format, format_identifier,
                      load_formats, normalize_formats, source_from_item)
from .validation import (ASKING_CODE_MAX_LEN, AUTH_GROUP_TYPES,
                         DEFAULT_AUTH_GROUPS, normalize_auth_groups)

__all__ = [
    # 错误
    "ConfigError", "SourceConfigError", "FormatConfigError",
    "ConfigAdaptFallback", "ConfigProblem",
    # 字段
    "Field", "FIELDS", "ALL_FIELDS", "FIELD_BY_PATH",
    "split_key",
    # 数据源 / 格式
    "SourceInfo", "UpdatePolicy", "source_from_item",
    "normalize_formats", "load_formats",
    "collect_sources", "collect_formats",
    "format_identifier", "find_format",
    # Web 权限组
    "AuthGroupSpec", "AUTH_GROUP_TYPES", "DEFAULT_AUTH_GROUPS",
    "normalize_auth_groups", "ASKING_CODE_MAX_LEN",
    # 外部 JSON 文档契约
    "SourceItem", "UpdatePolicyItem", "MethodSpec",
    "FormatItem", "PipelineStepDef",
    # JSON 读写
    "read_json", "write_json_atomic", "deep_merge", "load_config",
    # 通用解码
    "read_text_smart", "parse_json_list",
    # 配置诊断
    "render_problems", "report_problems",
    # 装配
    "AppConfig",
]
