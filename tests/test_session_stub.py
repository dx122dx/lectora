# -*- coding: utf-8 -*-
"""``_session_resources.pyi`` 守护：存根必须与 ``RESOURCES`` 同步。

测试不调用生成器（``tools/`` 是开发期脚本），只按结构比对生成物。
"""
from __future__ import annotations

import ast
from pathlib import Path

from src.core.resources import RESOURCES, STUB_IMPORTS

STUB = Path(__file__).resolve().parent.parent / "src" / "core" / \
    "_session_resources.pyi"


def _module() -> ast.Module:
    return ast.parse(STUB.read_text(encoding="utf-8"))


def _attrs(cls: ast.ClassDef) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in cls.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out[node.target.id] = ast.unparse(node.annotation)
    return out


def _imported_names(module: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in module.body:
        if isinstance(node, ast.ImportFrom):
            names.update(alias.name for alias in node.names)
    return names


def test_stub_lists_every_resource_in_order():
    classes = {node.name: node for node in _module().body
               if isinstance(node, ast.ClassDef)}
    cls = classes.get("SessionResources")
    assert cls is not None
    assert list(_attrs(cls)) == [spec.name for spec in RESOURCES]


def test_stub_annotations_match_resources():
    cls = next(node for node in _module().body
               if isinstance(node, ast.ClassDef))
    attrs = _attrs(cls)
    for spec in RESOURCES:
        assert attrs[spec.name] == spec.py_type, spec.name


def test_stub_imports_its_annotation_types():
    """注解里出现的类型必须在存根里可解析，否则类型检查器只能看到 Unknown。"""
    names = _imported_names(_module())
    for spec in RESOURCES:
        head = spec.py_type.split("|")[0].strip()
        assert head in names, f"{spec.name}: {spec.py_type} 未导入"


def test_stub_imports_match_declaration():
    module = _module()
    declared = {ast.unparse(node) for node in module.body
                if isinstance(node, ast.ImportFrom)
                and node.module != "__future__"}
    assert declared == set(STUB_IMPORTS)
