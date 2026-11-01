#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 Session 资源存根：src/core/_session_resources.pyi。

资源是运行期按 ``RESOURCES`` 表装到 ``Session`` 上的惰性属性（没有对应的类
体声明），存根提供静态类型，让 ``session.tasks`` / ``session.security`` 在
编辑器里可补全、可检查。

唯一来源是 ``src/core/resources.py`` 的 ``RESOURCES`` 与 ``STUB_IMPORTS``：
属性名、顺序、注解文本都从那里派生。生成物入库；``--check`` 只比较不写入。

用法：
    python tools/gen_session_stub.py           # 写入
    python tools/gen_session_stub.py --check   # 只校验
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.core.resources import RESOURCES, STUB_IMPORTS  # noqa: E402

TARGET = ROOT / "src" / "core" / "_session_resources.pyi"

HEADER = "# 由 tools/gen_session_stub.py 生成，勿手改。\n"

BASE_CLASS = "SessionResources"


def _render_pyi() -> str:
    out: list[str] = [HEADER, "from __future__ import annotations\n\n"]
    for line in STUB_IMPORTS:
        out.append(f"{line}\n")
    out.append(f"\n\nclass {BASE_CLASS}:\n")
    for spec in RESOURCES:
        out.append(f"    {spec.name}: {spec.py_type}\n")
    return "".join(out)


def main(argv: list[str]) -> int:
    pyi = _render_pyi()

    if "--check" in argv:
        current = (TARGET.read_text(encoding="utf-8")
                   if TARGET.is_file() else "")
        if current != pyi:
            print(f"生成物已漂移：{TARGET}")
            return 1
        print("生成物与 RESOURCES 一致")
        return 0

    TARGET.write_text(pyi, encoding="utf-8", newline="\n")
    print(f"已写入 {TARGET.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
