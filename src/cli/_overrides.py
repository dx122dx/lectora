# -*- coding: utf-8 -*-
"""CLI 启动期的 argv 剥离（``-cKEY=VALUE`` / ``--config FILE``）与
``--override`` 的解析 / 类别收敛。

``--override`` 是 :mod:`src.pipeline.overrides` 覆盖引擎的**命令行入口**：
命令行与文件形态共用同一套 ``Selector`` / ``Rule``；本模块只负责
「argparse 口径」——

- 解析失败 → ``argparse.ArgumentTypeError``（用法错误，退出 2）；
- category 由**命令上下文**补齐（``sources`` → ``source``，
  ``export`` → ``export``）；规则显式写了**其它**类别 → 用法错误。

文件形态（``data/overrides/*.json``）由覆盖引擎自己加载与应用
（``load_rules`` / ``apply_*_rules``），本模块不参与。
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from typing import Iterable, Optional

from ..core.console import err_console
from ..pipeline.overrides import (CATEGORIES, Rule, apply_format_rules,  # noqa: F401
                                  apply_pipeline_rules, apply_source_rules,
                                  match_names, parse_rule,
                                  parse_scalar)  # noqa: F401

CLI_ORIGIN = "--override"


# --------------------------------------------------------------------------- #
# -cKEY=VALUE / -DKEY=VALUE / --config FILE（启动期剥离）
# --------------------------------------------------------------------------- #

#: 引导键：必须早于 src 子模块加载 / 配置装配生效，只能经 ``-D`` 传入
#: （``-c`` 一律按未知键拒绝）。与 ``typecheck.CLI_MODE_KEY`` 等保持一致。
BOOT_KEYS = ("root", "data", "type.mode", "type.strict")


def _extract_defines(argv: list[str]) -> tuple[dict[str, str], list[str]]:
    """扫描 argv，剥离 ``-DKEY=VALUE``（引导键，只支持连写）。

    只接受 :data:`BOOT_KEYS`；其它 key 是用法错误（退出 2）——运行期
    配置请用 ``-c``。
    """
    defines: dict[str, str] = {}
    rest: list[str] = []
    for a in argv:
        if (a.startswith("-D") and len(a) > 3 and a[2] != "-"
                and "=" in a[2:]):
            key, _, value = a[2:].partition("=")
            key = key.strip()
            if key not in BOOT_KEYS:
                err_console.print(
                    f"[red]-D 只接受引导键：{'、'.join(BOOT_KEYS)}"
                    f"（{key} 是运行期配置，请用 -c）[/red]")
                sys.exit(2)
            defines[key] = value
            continue
        rest.append(a)
    return defines, rest


def _extract_overrides(argv: list[str]) -> tuple[dict[str, str], list[str]]:
    """扫描 argv，剥离所有 ``-cKEY=VALUE`` 形式的配置覆盖。

    引导键（:data:`BOOT_KEYS`）**不剥离**：它们不属于 ``-c`` 通道，留下让
    argparse 按未知选项报错（用 ``-D`` 传）。
    """
    overrides: dict[str, str] = {}
    rest: list[str] = []
    i = 0
    n = len(argv)
    while i < n:
        a = argv[i]

        if (a.startswith("-c") and len(a) > 3 and a[2] != "-"
                and "=" in a[2:]
                and a[2:].partition("=")[0].strip() not in BOOT_KEYS):
            key, _, value = a[2:].partition("=")
            overrides[key] = value
            i += 1
            continue

        if (a.startswith("-c") and len(a) > 2 and a[2] != "-"
                and "=" not in a[2:] and i + 1 < n):
            nxt = argv[i + 1]
            if nxt.startswith(".") and "=" in nxt:
                key, _, value = nxt[1:].partition("=")
                if key and (a[2:] + "." + key) not in BOOT_KEYS:
                    overrides[a[2:] + "." + key] = value
                    i += 2
                    continue

        rest.append(a)
        i += 1
    return overrides, rest


def _extract_config_file(argv: list[str]
                         ) -> tuple[Optional[str], list[str]]:
    """扫描 argv，剥离 ``--config FILE`` / ``--config=FILE``。"""
    config_file: Optional[str] = None
    rest: list[str] = []
    i = 0
    n = len(argv)
    while i < n:
        a = argv[i]
        if a == "--config":
            if i + 1 < n:
                config_file = argv[i + 1]
                i += 2
                continue
            rest.append(a)
            i += 1
            continue
        if a.startswith("--config="):
            config_file = a[len("--config="):]
            i += 1
            continue
        rest.append(a)
        i += 1
    return config_file, rest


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
        sys.exit(2)


__all__ = [
    "BOOT_KEYS", "_extract_overrides", "_extract_defines",
    "_extract_config_file",
    "_override_type", "with_default_category", "cli_rules",
]
