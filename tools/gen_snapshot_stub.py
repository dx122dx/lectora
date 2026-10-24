#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成配置快照的类型存根：src/core/config/snapshot.pyi。

运行时快照是 ``types.SimpleNamespace``（不需要生成 .py）；存根只提供静态
类型，让 ``config.snapshot.server.auth.token_ttl`` 在编辑器里可补全、可检查。

唯一来源是 ``src/core/config/fields.py`` 的 ``FIELDS``：字段名、层级、
适配器类型都从那里派生。生成物入库；``--check`` 只比较不写入。

用法：
    python tools/gen_snapshot_stub.py           # 写入
    python tools/gen_snapshot_stub.py --check   # 只校验
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.core.config.fields import FIELDS, Field  # noqa: E402

TARGET = ROOT / "src" / "core" / "config" / "snapshot.pyi"

HEADER = "# 由 tools/gen_snapshot_stub.py 生成，勿手改。\n"

ROOT_CLASS = "ConfigSnapshot"


# --------------------------------------------------------------------------- #
# 结构遍历
# --------------------------------------------------------------------------- #

def _nodes(table: dict, prefix: tuple[str, ...] = ()):
    """按声明顺序产出 ``(路径, 子表)``，路径段保留 JSON 原始名。"""
    yield prefix, table
    for key, value in table.items():
        if isinstance(value, dict):
            yield from _nodes(value, prefix + (key,))


def _class_name(prefix: tuple[str, ...]) -> str:
    if not prefix:
        return ROOT_CLASS
    parts = "".join(
        seg.replace("-", "_").title().replace("_", "") for seg in prefix)
    return f"{parts}Node"


def _attr(key: str) -> str:
    return key.replace("-", "_")


def _py_type(field: Field) -> str:
    """注解文本由适配器自己给出（``ConfigType.py_type``），这里不做类型分派。"""
    return field.type.py_type


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #

def _render_pyi() -> str:
    out: list[str] = [
        HEADER,
        "from __future__ import annotations\n\n",
        "from pathlib import Path\n",
        "from typing import Any, Optional\n",
    ]
    for prefix, table in _nodes(FIELDS):
        cls = _class_name(prefix)
        out.append(f"\n\nclass {cls}:\n")
        for key, value in table.items():
            if isinstance(value, dict):
                out.append(f"    {_attr(key)}: {_class_name(prefix + (key,))}\n")
            else:
                out.append(f"    {_attr(key)}: {_py_type(value)}\n")
    out.append(
        "\n\ndef build_snapshot("
        "values: dict[tuple[str, ...], Any]) -> ConfigSnapshot: ...\n")
    return "".join(out)


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #

def main(argv: list[str]) -> int:
    pyi = _render_pyi()

    if "--check" in argv:
        current = (TARGET.read_text(encoding="utf-8")
                   if TARGET.is_file() else "")
        if current != pyi:
            print(f"生成物已漂移：{TARGET}")
            return 1
        print("生成物与 FIELDS 一致")
        return 0

    TARGET.write_text(pyi, encoding="utf-8", newline="\n")
    print(f"已写入 {TARGET.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
