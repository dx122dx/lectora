# -*- coding: utf-8 -*-
"""``Session`` 字段声明守护：``if TYPE_CHECKING`` 生成区必须与 ``_REGISTRY`` 同步。

测试不调用生成器（``tools/`` 是开发期脚本），只按结构比对生成物。

为什么不是 ``.pyi``：``session.pyi`` 会遮蔽 ``session.py``，让实现自身对
``self.security`` 等属性的访问失去类型。字段注解因此内嵌在类体内。
"""
from __future__ import annotations

import re
from pathlib import Path

# 导入 = 注册：与入口一致，模块被导入时 @field 才写入 _REGISTRY
import lectora.components.config.component  # noqa: F401
import lectora.components.content.library  # noqa: F401
import lectora.components.module.registry  # noqa: F401
import lectora.components.paths.component  # noqa: F401
import lectora.components.plugin.registry  # noqa: F401
import lectora.components.plugin.view  # noqa: F401
import lectora.components.resource.uri  # noqa: F401
import lectora.components.catalog  # noqa: F401
import lectora.components.security  # noqa: F401
import lectora.components.task.manager  # noqa: F401
from lectora.core.session import marks

SOURCE = Path(__file__).resolve().parent.parent / "src" / "lectora" / "core" / "session" / \
    "session.py"

FIELD_RE = re.compile(r'^\s+(\w+): "(.+)"$')


def _declared() -> dict[str, str]:
    """解析 ``session.py`` 生成区里的字段注解。"""
    text = SOURCE.read_text(encoding="utf-8")
    start = text.index("# >>> BEGIN >>>")
    end = text.index("# <<< END <<<", start)
    out: dict[str, str] = {}
    for line in text[start:end].splitlines():
        match = FIELD_RE.match(line)
        if match:
            out[match.group(1)] = match.group(2)
    return out


def test_declares_every_registered_field():
    declared = _declared()
    assert set(declared) == set(marks._REGISTRY)


def test_declarations_match_registry_types():
    declared = _declared()
    for name, spec in marks._REGISTRY.items():
        assert declared[name] == spec.py_type, name


def test_stub_imports_are_absolute_and_collected():
    """``stub_import`` 声明一律写绝对路径，生成器才不用猜包层级。"""
    for line in marks.collected_stub_imports():
        assert line.startswith("from lectora."), line
