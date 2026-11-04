# -*- coding: utf-8 -*-
"""启动参数的声明表（唯一来源）。

键即 ``-D`` 的键（含 ``.``）：它不属于配置文件，写进 ``config.json`` 只会被
当未知键告警。表是扁平结构，快照属性名把 ``.`` / ``-`` 换成 ``_``
（``type.mode`` → ``type_mode``）。
"""
from __future__ import annotations

from typing import Any

from lectora.utils.config import (BOOL_OPT, BOOL_STRICT, PATH, PATH_OPT, STR_OPT,
                           AdaptFallback, Field)
from lectora.utils.config.fields import ConfigTable


def _type_mode(value: Any) -> Any:
    """类型检查模式必须是 ``MODES`` 之一；值仍以字符串保存。

    本模块在 CLI / Session 之前导入，``typecheck`` 只依赖标准库，延迟到校验
    时才导入，避免把 hook 安装时机牵连进来。
    """
    from lectora.typecheck import Mode

    try:
        Mode.parse(value)
    except ValueError as e:
        raise AdaptFallback(str(e)) from e
    return value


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
    "type.mode": Field(
        STR_OPT, None,
        description="类型检查模式：trace / debug / productive / optimized",
        validator=_type_mode),
    "type.strict": Field(
        BOOL_OPT, None,
        description="外部边界校验失败是否抛错"),
    "config.fail-fast": Field(
        BOOL_STRICT, False,
        description="配置问题汇总后报错退出"),
}

#: ``-D`` 接受的键（声明顺序；错误文案与帮助都从这里取）。
BOOT_KEYS: tuple[str, ...] = tuple(BOOT_FIELDS)

__all__ = ["BOOT_FIELDS", "BOOT_KEYS"]
