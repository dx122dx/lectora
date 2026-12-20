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

from lectora.utils.config import (BOOL, JSON, PATH, PATH_LIST, PATH_OPT, STR,
                                Field, FloatType, IntType)
from lectora.utils.config.fields import ConfigTable
from .validation import (ASKING_CODE_MAX_LEN, DEFAULT_AUTH_GROUPS,
                         normalize_auth_groups)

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

    # -------- 网络 / 服务 -------- #
    "server": {
        "host": Field(STR, "127.0.0.1",
                      description="browse 服务默认监听地址"),
        "port": Field(IntType(min=1, max=65535), 8000,
                      description="browse 服务默认监听端口（1-65535）"),
        # 网页授权（权限组 / cookie 有效期）
        "auth": {
            "cookie-days": Field(
                IntType(min=0, strict=False), 30,
                description="浏览器授权 cookie 的有效天数；"
                            "0 = 会话级（关浏览器即失效）；"
                            "token-max-ttl 生效时改由它决定 cookie 存活"),
            "token-ttl": Field(
                IntType(min=0), 86400,
                description="browse token 单次有效期（秒）：页面会自动续期，"
                            "默认 86400 = 24 小时；"
                            "0 = 不过期"),
            "token-max-ttl": Field(
                IntType(min=0), 2592000,
                description="token 续期的绝对上限（自签发起算的秒数）："
                            "默认 2592000 = 30 天；0 = 不限制"),
            "groups": Field(
                JSON, DEFAULT_AUTH_GROUPS,
                description="网页可申请的权限组：组名 → {label, permission[]"
                            "（通配符）, type: required|default|optional}；"
                            "配置后整体覆盖内置默认",
                validator=normalize_auth_groups),
            "asking-code": {
                "length": Field(
                    IntType(min=0, max=ASKING_CODE_MAX_LEN), 6,
                    description="网页授权的人工核对码位数：0 = 不使用核对码"
                                "（退回 y/N 确认），正数 = N 位数字；"
                                f"上限 {ASKING_CODE_MAX_LEN}"),
                "shown-in-console": Field(
                    BOOL, True,
                    description="是否把核对码打印到服务端控制台"
                                "（浏览器窗口始终显示核对码）"),
            },
        }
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
