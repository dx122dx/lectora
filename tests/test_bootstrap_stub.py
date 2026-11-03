# -*- coding: utf-8 -*-
"""``bootstrap/params.pyi`` 守护：``ComponentParams`` 必须与 ``@marks.params`` 同步。"""
from __future__ import annotations

import ast
from pathlib import Path

import lectora.components.config.component  # noqa: F401
import lectora.components.paths.component  # noqa: F401
import lectora.components.catalog  # noqa: F401
import lectora.components.content.library  # noqa: F401
import lectora.components.module.registry  # noqa: F401
import lectora.components.plugin.registry  # noqa: F401
import lectora.components.plugin.view  # noqa: F401
import lectora.components.resource.uri  # noqa: F401
import lectora.components.security  # noqa: F401
import lectora.components.task.manager  # noqa: F401
from lectora.core.session import marks

PARAMS_PYI = (Path(__file__).resolve().parent.parent
              / "src" / "lectora" / "core" / "bootstrap" / "params.pyi")


def _attrs() -> dict[str, str]:
    module = ast.parse(PARAMS_PYI.read_text(encoding="utf-8"))
    for node in module.body:
        if isinstance(node, ast.ClassDef) and node.name == "ComponentParams":
            return {n.target.id: ast.unparse(n.annotation)
                    for n in node.body
                    if isinstance(n, ast.AnnAssign)
                    and isinstance(n.target, ast.Name)}
    raise AssertionError("params.pyi 缺少 ComponentParams")


def test_declares_every_component_with_params():
    declared = _attrs()
    expected = {spec.name: spec.params_type.__name__
                for spec in marks._REGISTRY.values()
                if spec.params_type is not None}
    assert declared == expected


def test_imports_match_declared_types():
    module = ast.parse(PARAMS_PYI.read_text(encoding="utf-8"))
    imported = {alias.name for node in module.body
                if isinstance(node, ast.ImportFrom)
                for alias in node.names}
    assert set(_attrs().values()) <= imported
