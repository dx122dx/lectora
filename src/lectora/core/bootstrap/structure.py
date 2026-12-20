# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""启动参数的声明表（唯一来源）。

键即 ``-D`` 的键（含 ``.``）：它不属于配置文件，写进 ``config.json`` 只会被
当未知键告警。表是扁平结构，快照属性名把 ``.`` / ``-`` 换成 ``_``
（``config.fail-fast`` → ``config_fail_fast``）。
"""
from __future__ import annotations

from lectora.utils.config import BOOL_STRICT, PATH, PATH_OPT, Field
from lectora.utils.config.fields import ConfigTable


BOOT_FIELDS: ConfigTable = {
    "root": Field(
        PATH, None,
        description="项目根目录"),
    "data": Field(
        PATH, None,
        description="data 目录（含 config.json）"),
    "config.file": Field(
        PATH_OPT, None,
        description="配置文件；给定时忽略 data/config.json"),
    "config.fail-fast": Field(
        BOOL_STRICT, False,
        description="配置问题汇总后报错退出"),
}

#: ``-D`` 接受的键（声明顺序；错误文案与帮助都从这里取）。
BOOT_KEYS: tuple[str, ...] = tuple(BOOT_FIELDS)

__all__ = ["BOOT_FIELDS", "BOOT_KEYS"]
