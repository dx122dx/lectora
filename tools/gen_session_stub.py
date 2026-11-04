#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""维护 Session 的类型生成区与 ``ComponentParams`` 存根。

组件属性由运行期 ``install()`` 动态挂载，静态检查器看不到，因此在
``Session`` 类体内用 ``if TYPE_CHECKING:`` 写一份「类型 import + 字段注解」。
这份内容不能手写（必然漂移），本工具把它与 ``@field`` 注册表对齐：

- **import**：由各 Component 上的 ``@stub_import`` 声明（绝对路径），
  这里转成相对路径并按模块合并；
- **字段**：由 :data:`lectora.core.session.marks._REGISTRY` 派生。

组件的参数类型由 ``@marks.params(...)`` 声明，同一份注册表据此生成
``lectora/core/bootstrap/params.pyi`` —— ``ComponentParams`` 的字段名与
``@field`` 一一对应，值是各组件自己的 TypedDict。

为什么 Session 不用 ``.pyi`` 存根：``session.pyi`` 会遮蔽同名的
``session.py``，让实现自身对 ``self.security`` 等属性的访问失去类型
（Pylance 会把 ``Session`` 当成只有存根里那些成员）。``config/schema.pyi``
与 ``bootstrap/params.pyi`` 可行是因为同名的 ``.py`` 里没有自引用。

用法：
    python tools/gen_session_stub.py           # 就地重写生成区与存根
    python tools/gen_session_stub.py --check    # 只校验（CI / 测试用）
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# 导入 = 注册：组件分散在各子包，模块被导入时 @field 才写入 _REGISTRY。
# 这是「入口负责导入」在工具里的对应实现，不放进 lectora 以免造成反向依赖。
import lectora.components.cli  # noqa: E402,F401
import lectora.components.config.component  # noqa: E402,F401
import lectora.components.content.library  # noqa: E402,F401
import lectora.components.module.registry  # noqa: E402,F401
import lectora.components.paths.component  # noqa: E402,F401
import lectora.components.pipeline.state  # noqa: E402,F401
import lectora.components.plugin.registry  # noqa: E402,F401
import lectora.components.plugin.view  # noqa: E402,F401
import lectora.components.resource.uri  # noqa: E402,F401
import lectora.components.catalog  # noqa: E402,F401
import lectora.components.security  # noqa: E402,F401
import lectora.components.task.manager  # noqa: E402,F401
from lectora.core.session import marks  # noqa: E402

TARGET = ROOT / "src" / "lectora" / "core" / "session" / "session.py"
PARAMS_TARGET = ROOT / "src" / "lectora" / "core" / "bootstrap" / "params.pyi"

CURRENT_PACKAGE = ("lectora", "core", "session")
INDENT = " " * 4          # 类体内：字段注解 / maybe 重载
IMPORT_INDENT = " " * 8   # 类体内 if TYPE_CHECKING: 之下

BLOCK_RE = re.compile(
    r"(?P<begin>[ ]*# 由 tools/gen_session_stub\.py 自动维护的注解。\n"
    r"[ ]*# >>> BEGIN >>>\n)"
    r"(?P<body>.*?)"
    r"(?P<end>[ ]*# <<< END <<<)",
    re.S,
)

PARAMS_HEADER = (
    "# -*- coding: utf-8 -*-\n"
    '"""由 tools/gen_session_stub.py 自动维护：ComponentParams 的字段类型。"""\n'
)


# --------------------------------------------------------------------------- #
# 绝对路径 → 相对路径
# --------------------------------------------------------------------------- #

def _relative(module: str) -> str:
    """把 ``lectora.a.b`` 转成相对 ``lectora/core/session`` 的 import 模块名。"""
    parts = module.split(".")
    common = 0
    for here, there in zip(parts, CURRENT_PACKAGE):
        if here != there:
            break
        common += 1
    ups = len(CURRENT_PACKAGE) - common
    rest = ".".join(parts[common:])
    return "." * (ups + 1 if rest else ups) + rest


def _imports_block() -> list[str]:
    """``stub_import`` 的绝对路径 → 相对路径，同模块合并成一行。"""
    grouped: dict[str, list[str]] = {}
    for line in marks.collected_stub_imports():
        module, _, names = line.partition(" import ")
        module = module[len("from "):].strip()
        grouped.setdefault(_relative(module), []).extend(
            name.strip() for name in names.split(","))
    return [
        f"{IMPORT_INDENT}from {module} import "
        f"{', '.join(sorted(set(grouped[module])))}\n"
        for module in sorted(grouped)
    ]


def _render_block() -> str:
    specs = sorted(marks._REGISTRY.values(), key=lambda s: s.name)
    out = [f"{INDENT}if TYPE_CHECKING:\n"]
    out.extend(_imports_block())
    out.append("\n")
    out.extend(f'{INDENT}{spec.name}: "{spec.stub_spec.py_type}"\n'
               for spec in specs)
    out.append("\n")
    # 可能不可用的字段要多给一个重载：单条 overload 不合法，因此全覆盖
    for spec in specs:
        out.append(
            f'{INDENT}@overload\n'
            f'{INDENT}def maybe(self, name: Literal["{spec.name}"]) -> '
            f'Optional["{spec.stub_spec.py_type}"]: ...\n')
    return "".join(out)


def _render_params_stub() -> str:
    """``@marks.params`` 声明 → ``ComponentParams`` 的 pyi。"""
    specs = [(spec.name, spec.stub_spec.params_type)
             for spec in sorted(marks._REGISTRY.values(), key=lambda s: s.name)
             if spec.stub_spec.params_type is not None]
    imports: dict[str, str] = {}
    for _, typ in specs:
        assert typ is not None
        module = typ.__module__
        known = imports.get(typ.__name__)
        if known is not None and known != module:
            raise SystemExit(
                f"params 类型重名：{typ.__name__}（{known} / {module}）")
        imports[typ.__name__] = module

    out = [PARAMS_HEADER, "from types import SimpleNamespace\n\n"]
    out.extend(f"from {module} import {name}\n"
               for name, module in sorted(imports.items()))
    out.append("\nclass ComponentParams(SimpleNamespace):\n")
    if specs:
        out.extend(f"    {field}: {typ.__name__}\n"  # type: ignore[union-attr]
                   for field, typ in specs)
    else:
        out.append("    pass\n")
    return "".join(out)


def main(argv: list[str]) -> int:
    check = "--check" in argv
    source = TARGET.read_text(encoding="utf-8")
    match = BLOCK_RE.search(source)
    if match is None:
        print(f"找不到生成区标记：{TARGET}")
        return 1

    ok = True
    expected = _render_block()
    actual = match.group("body")
    if actual == expected:
        print("Session 生成区与 _REGISTRY / stub_import 一致")
    elif check:
        print(f"生成区已与 _REGISTRY / stub_import 漂移：{TARGET}")
        print("实际：")
        print(actual)
        print("应为：")
        print(expected)
        ok = False
    else:
        TARGET.write_text(
            source[:match.start("body")] + expected + source[match.end("body"):],
            encoding="utf-8", newline="\n")
        print(f"已更新 {TARGET.name} 的类型生成区")

    params_expected = _render_params_stub()
    params_actual = (PARAMS_TARGET.read_text(encoding="utf-8")
                     if PARAMS_TARGET.is_file() else "")
    if params_actual == params_expected:
        print(f"{PARAMS_TARGET.name} 与 @marks.params 一致")
    elif check:
        print(f"存根已与 @marks.params 漂移：{PARAMS_TARGET}")
        ok = False
    else:
        PARAMS_TARGET.write_text(params_expected, encoding="utf-8", newline="\n")
        print(f"已更新 {PARAMS_TARGET.name}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
