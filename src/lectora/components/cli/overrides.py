# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``--override`` 的解析 / 类别收敛（覆盖引擎的命令行入口）。

保留参数（``-c`` / ``-D``）的启动期剥离
**不在这里** —— 见 :mod:`lectora.cli._reserved`；本模块只负责「argparse 口径」：

- 解析失败 → ``argparse.ArgumentTypeError``（用法错误，退出 2）；
- category 由**命令上下文**补齐（``sources`` → ``source``，
  ``export`` → ``export``）；规则显式写了**其它**类别 → 用法错误。

``--override`` 与文件形态共用同一套 ``Selector`` / ``Rule``；文件形态
（``data/overrides/*.json``）由覆盖引擎自己加载与应用（``Pipeline.rules`` /
``apply_*_rules``），本模块不参与。
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from typing import Iterable

from lectora.utils.console import err_console
from .exit import Exit
from lectora.components.pipeline.overrides import (CATEGORIES, Rule, apply_format_rules,  # noqa: F401
                                  apply_pipeline_rules, apply_source_rules,
                                  parse_rule, parse_scalar)  # noqa: F401

CLI_ORIGIN = "--override"

#: ``--override`` 的帮助文本（sources / export 共用）。
OVERRIDE_HELP = (
    "临时覆盖源 / 格式的 pipeline（只改 params）。\n"
    "  [category/]NAME[@M1,M2]$PATH=VALUE\n"
    "  NAME$PATH=VALUE          改所有 module 的 params\n"
    "  NAME@M1,M2$PATH=VALUE    改指定 module 的 params\n"
    "category ∈ source/export/pipeline（命令行可省，按命令上下文补）；\n"
    "PATH 支持 dot 与数字索引（a.0.b）；MOD 全数字 = pipeline 索引，\n"
    "否则按 module 名（裸名走\"内置优先 + 唯一匹配\"）。\n"
    "持久化覆盖见 data/overrides/*.json（docs/config.md）。"
)


def _override_type(s: str) -> Rule:
    """argparse 的 ``type``：解析一条命令行覆盖规则（失败 = 用法错误）。"""
    try:
        return parse_rule(s, where=CLI_ORIGIN)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def with_default_category(rules: Iterable[Rule], category: str) -> list[Rule]:
    """把命令行规则收敛到当前命令的类别。

    未写类别 → 补上；写了**其它**类别 → ``ArgumentTypeError``（退出 2）。
    显式写了多个类别（含当前类别）→ 原样保留。
    """
    out: list[Rule] = []
    for rule in rules:
        cats = rule.selector.categories
        if not cats:
            out.append(replace(
                rule, selector=replace(rule.selector,
                                       categories=(category,))))
            continue
        if category not in cats:
            raise argparse.ArgumentTypeError(
                f"--override 规则 {rule.text!r} 属于 "
                f"{'/'.join(cats)}，当前命令只接受 {category}"
                f"（可用：{'/'.join(CATEGORIES)}）")
        out.append(rule)
    return out


def cli_rules(rules: Iterable[Rule], category: str) -> list[Rule]:
    """命令行 ``--override`` → 收类别的规则列表。

    类别冲突 = 用法错误：打印原因并 **退出 2**（与 argparse 用法错误同口径）。
    """
    try:
        return with_default_category(rules, category)
    except argparse.ArgumentTypeError as e:
        err_console.print(f"[red]{e}[/red]")
        sys.exit(int(Exit.CONFIG))


__all__ = ["CLI_ORIGIN", "OVERRIDE_HELP", "_override_type",
           "with_default_category", "cli_rules"]
