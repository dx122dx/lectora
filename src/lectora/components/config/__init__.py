# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""全应用配置：声明表 + 装载 + 快照。

子模块分工：
    structure.py    应用配置的声明表 FIELDS（唯一来源）
    schema.py       ``schema = ConfigSchema(FIELDS)``（静态类型见 schema.pyi）
    loader.py       配置文件来源（读盘与合并）
    app.py          AppConfig：快照 + 诊断，以及装载入口
    adapters.py     值适配器的公开面（实现在 ``lectora.utils.config``）
    errors.py       错误类型的公开面
    validation.py   取值校验（权限组等）
    contracts.py    与本配置相关的外部 JSON 文档契约（TypedDict）

数据源与导出格式的模型、加载与视图在 :mod:`lectora.components.catalog`。

装载管线（``schema.load``）与字段元数据都在 ``lectora.utils.config``：声明一张
嵌套表，键名 / 属性名 / 默认值 / 校验 / 帮助表 / 静态类型全部由它派生。

引导键（不在 FIELDS 里，只能经 ``-D`` 传入；见 docs/config.md）：
    - ``root``：项目根目录
    - ``data``：data 目录（要在它确定后才能找到 ``data/config.json``）
    - ``config.file``：配置文件（给定时忽略 ``data/config.json``）
    - ``config.fail-fast``：配置问题汇总后是否报错退出

配置优先级（见 docs/config.md）：
    -cKEY=VALUE  >  -Dconfig.file=FILE  >  data/config.json  >  内置默认

目录：
    data/config.json              默认配置（-Dconfig.file 可替代）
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

from lectora.utils.config import (ConfigSchema, Field, Problem, render_problems,
                                split_key)
from .app import AppConfig, load_app_config
from .contracts import AuthGroupSpec, PipelineStepDef
from .errors import ConfigError
from .loader import load_config, report_problems
from .schema import schema as _schema
from .structure import FIELDS
from .validation import (ASKING_CODE_MAX_LEN, AUTH_GROUP_TYPES,
                         DEFAULT_AUTH_GROUPS, normalize_auth_groups)

#: ``((键路径, Field), ...)``：声明顺序。
ALL_FIELDS: tuple[tuple[tuple[str, ...], Field], ...] = _schema.fields

#: ``{键路径: Field}``。
FIELD_BY_PATH: dict[tuple[str, ...], Field] = _schema.field_by_path

__all__ = [
    # 错误
    "ConfigError",
    # 字段 / schema
    "Field", "FIELDS", "ALL_FIELDS", "FIELD_BY_PATH", "split_key",
    "ConfigSchema", "Problem",
    # Web 权限组
    "AuthGroupSpec", "AUTH_GROUP_TYPES", "DEFAULT_AUTH_GROUPS",
    "normalize_auth_groups", "ASKING_CODE_MAX_LEN",
    # 外部 JSON 文档契约
    "PipelineStepDef",
    # 配置装载
    "load_config",
    # 配置诊断
    "render_problems", "report_problems",
    # 装配
    "AppConfig", "load_app_config",
]
