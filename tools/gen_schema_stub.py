#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""生成配置 schema 的类型存根：``schema.pyi``。

运行时快照是 ``types.SimpleNamespace``（不需要生成 .py）；存根只提供静态
类型，让 ``config.snapshot.server.auth.token_ttl`` 这类访问在编辑器里可补全、
可检查，并让 ``schema.load(...)`` 的返回值带上节点类型。

唯一来源是各域的 ``structure.py``（声明表）。生成物入库；``--check`` 只比较
不写入。

用法：
    python tools/gen_schema_stub.py                 # 写入全部目标
    python tools/gen_schema_stub.py config          # 只写 config 目标
    python tools/gen_schema_stub.py --check         # 只校验
"""
from __future__ import annotations

import importlib
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

HEADER = "# 由 tools/gen_schema_stub.py 生成，勿手改。\n"


@dataclass(frozen=True)
class Target:
    """一个域：声明表 → 存根文件。"""

    name: str                 # 命令行选择用的短名
    module: str               # 声明表所在模块
    table: str                # 表变量名
    root_class: str           # 根节点类名
    schema_name: str          # schema 实例变量名
    output: Path


TARGETS: tuple[Target, ...] = (
    Target(
        name="config",
        module="lectora.components.config.structure",
        table="FIELDS",
        root_class="ConfigSnapshot",
        schema_name="schema",
        output=ROOT / "src" / "lectora" / "components" / "config" / "schema.pyi",
    ),
    Target(
        name="boot",
        module="lectora.core.bootstrap.structure",
        table="BOOT_FIELDS",
        root_class="BootSnapshot",
        schema_name="boot_schema",
        output=ROOT / "src" / "lectora" / "core" / "bootstrap" / "schema.pyi",
    ),
)


def _table(target: Target) -> dict:
    return getattr(importlib.import_module(target.module), target.table)


def _nodes(table: dict, prefix: tuple[str, ...] = ()):
    """按声明顺序产出 ``(键路径, 子表)``，路径段保留原始名。"""
    yield prefix, table
    for key, value in table.items():
        if isinstance(value, dict):
            yield from _nodes(value, prefix + (key,))


def _class_name(prefix: tuple[str, ...], root_class: str) -> str:
    if not prefix:
        return root_class
    parts = "".join(
        seg.replace(".", "_").replace("-", "_").title().replace("_", "")
        for seg in prefix)
    return f"{parts}Node"


def _attr(key: str) -> str:
    return key.replace(".", "_").replace("-", "_")


def _py_type(field: object) -> str:
    """注解文本由适配器自己给出（``ValueType.py_type``），这里不做类型分派。"""
    return field.type.py_type  # type: ignore[attr-defined]


def _render(target: Target) -> str:
    table = _table(target)
    out: list[str] = [
        HEADER,
        "from __future__ import annotations\n\n",
        "from pathlib import Path\n",
        "from typing import Any, Final, Optional\n\n",
        "from lectora.utils.config import ConfigSchema\n",
    ]
    for prefix, sub in _nodes(table):
        cls = _class_name(prefix, target.root_class)
        out.append(f"\n\nclass {cls}:\n")
        for key, value in sub.items():
            attr = _attr(key)
            if isinstance(value, dict):
                out.append(
                    f"    {attr}: {_class_name(prefix + (key,), target.root_class)}\n")
            else:
                out.append(f"    {attr}: {_py_type(value)}\n")
    out.append(
        f"\n\n{target.schema_name}: Final[ConfigSchema[{target.root_class}]]\n")
    return "".join(out)


def _selected(argv: list[str]) -> list[Target]:
    names = [a for a in argv if not a.startswith("-")]
    if not names:
        return list(TARGETS)
    known = {t.name: t for t in TARGETS}
    unknown = [n for n in names if n not in known]
    if unknown:
        print(f"未知目标：{', '.join(unknown)}")
        raise SystemExit(2)
    return [known[n] for n in names]


def main(argv: list[str]) -> int:
    check = "--check" in argv
    failed = 0
    for target in _selected(argv):
        rel = target.output.relative_to(ROOT)
        pyi = _render(target)
        if check:
            current = (target.output.read_text(encoding="utf-8")
                       if target.output.is_file() else "")
            if current != pyi:
                print(f"生成物已漂移：{rel}")
                failed += 1
            else:
                print(f"一致：{rel}")
            continue
        target.output.write_text(pyi, encoding="utf-8", newline="\n")
        print(f"已写入 {rel}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
