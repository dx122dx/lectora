# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""应用配置的声明表（唯一来源）。

表用嵌套字典表达层级（结构即层级，键即 JSON 原始名称）：每个叶子是一个
:class:`~lectora.utils.config.Field`，键名 / 属性名 / 默认值 / 校验 / 帮助表 /
静态类型都由它派生。引导键（``root`` / ``data`` / ``config.file`` /
``config.fail-fast``）**不在本表里**：它们属于启动参数，只经 ``-D`` 传入
（见 ``lectora.core.bootstrap.structure``）。
"""
from __future__ import annotations

from typing import Any

from lectora.utils.config import (BOOL, PATH, PATH_LIST, PATH_OPT, STR,
                                Field, FloatType, IntType)
from lectora.utils.config.fields import ConfigTable

FIELDS: ConfigTable = {
    # -------- 路径 -------- #
    "content": Field(PATH, "content",
                     description="章节库根目录（VFS 根）"),
    "assets": Field(PATH, "assets",
                    description="资源缓存根目录"),
    "sources": Field(PATH_LIST, ["data/sources.json"],
                     description="数据源配置文件（os.pathsep 分隔）"),
    "export-config": Field(PATH_LIST, ["data/exports.json"],
                           description="导出格式配置文件（os.pathsep 分隔）"),
    "overrides": Field(PATH, "data/overrides",
                       description="覆盖表目录（*.json 合并；"
                                   "source / export / pipeline）"),

    # -------- 插件 -------- #
    "plugins": Field(PATH, "plugins",
                     description="插件目录"),
    "plugin": {
        "enabled": Field(BOOL, True,
                         description="是否加载插件"),
        "trusted": Field(BOOL, False,
                         description="跳过插件首次信任询问"
                                     "（用于 CI / 可信环境）"),
        "strict": Field(BOOL, False,
                        description="插件加载失败是否终止"),
    },

    # -------- 日志 -------- #
    "log": {
        "level": Field(STR, "INFO",
                       description="日志级别：DEBUG / INFO / WARNING / "
                                   "ERROR / CRITICAL；"
                                   "支持分模块 a=LVL,b=LVL"),
        "file": Field(PATH_OPT, None,
                      description="额外写入的日志文件"
                                  "（DEBUG 全量、含日期）；留空 = 不写"),
        "stream": Field(STR, "stdout",
                        description="日志与进度条的输出流："
                                    "stdout（默认，2> 重定向后仍可见）"
                                    " / stderr"),
    },

    # -------- 导出 -------- #
    "export": {
        "warm-images": Field(BOOL, True,
                             description="导出时预热图片"
                                         "（下载到本地缓存）"),
    },

    # -------- 任务 -------- #
    "tasks": {
        "dir": Field(PATH, "tasks",
                     description="任务工作/产物根目录（temp 与 product 两区）"),
        "task-ttl": Field(
            FloatType(min=0), 1800.0,
            description="无产物结束态任务在内存表保留的秒数；0 = 不自动回收"),
        "max-tasks": Field(
            IntType(min=0), 200,
            description="无产物结束态任务的表容量；0 = 不限"),
        "stale-after": Field(
            FloatType(min=0), 3600.0,
            description="运行中任务无心跳多久判僵尸（秒）；0 = 不判"),
        "log-limit": Field(
            IntType(min=0), 200,
            description="每个任务保留的日志条数；0 = 不保留"),
        "product-ttl": Field(
            FloatType(min=0), 86400.0,
            description="普通任务产物的保留秒数；0 = 不自动过期"),
        "web-product-ttl": Field(
            FloatType(min=0), 7200.0,
            description="网页导出产物的保留秒数；0 = 不自动过期"),
        "product-max-size": Field(
            IntType(min=0), 2147483648,
            description="产物总量上限（字节）；0 = 不限"),
        "orphan-grace": Field(
            FloatType(min=0), 3600.0,
            description="无索引归属的产物目录宽限秒数"),
        "sweep-interval": Field(
            FloatType(min=0), 600.0,
            description="后台清理周期（秒）；0 = 不启动后台清理"),
    },

    # -------- 边界校验 -------- #
    "type": {
        "check": {
            "max-rate": Field(
                IntType(min=-1), -1,
                description="边界校验频率：-1 = 每次都校验，0 = 关闭，"
                            "N = 每个校验点每秒最多 N 次（超出静默跳过）"),
            "bucket-capacity": Field(
                IntType(min=1), 1024,
                description="节流桶与跳过计数表的条目上限"),
            "bucket-ttl": Field(
                IntType(min=1), 300,
                description="节流桶闲置回收时间（秒）"),
            "report-interval": Field(
                IntType(min=1), 60,
                description="节流跳过汇总间隔（秒）"),
        },
        "strict": Field(BOOL, False,
                        description="边界校验失败是否抛错"),
    },
}

__all__ = ["FIELDS"]
