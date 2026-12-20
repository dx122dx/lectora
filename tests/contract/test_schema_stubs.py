# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""schema.pyi 守护：两份存根必须与各自的声明表同步。

测试不调用生成器（tools/ 是开发期脚本），只按结构比对生成物。
"""
from __future__ import annotations

import ast
from pathlib import Path

from lectora.components.config import FIELDS
from lectora.core.bootstrap import BOOT_FIELDS
from tests._paths import ROOT

#: (存根路径, 根节点类名, 声明表, schema 变量名)
STUBS = (
    (ROOT / "src" / "lectora" / "components" / "config" / "schema.pyi", "ConfigSnapshot", FIELDS, "schema"),
    (ROOT / "src" / "lectora" / "core" / "bootstrap" / "schema.pyi", "BootSnapshot",
     BOOT_FIELDS, "boot_schema"),
)


def _module(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _classes(module: ast.Module) -> dict[str, ast.ClassDef]:
    return {node.name: node for node in module.body
            if isinstance(node, ast.ClassDef)}


def _ann_attrs(cls: ast.ClassDef) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in cls.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out[node.target.id] = ast.unparse(node.annotation)
    return out


def _ann_all(module: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in module.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out[node.target.id] = ast.unparse(node.annotation)
    return out


def _check_attrs(table: dict, classes: dict[str, ast.ClassDef],
                 cls_name: str) -> None:
    cls = classes.get(cls_name)
    assert cls is not None, cls_name
    attrs = _ann_attrs(cls)
    for key, value in table.items():
        attr = key.replace(".", "_").replace("-", "_")
        assert attr in attrs, f"{cls_name}.{attr} 缺失"
        if isinstance(value, dict):
            _check_attrs(value, classes, attrs[attr])
        else:
            assert attrs[attr] == value.type.py_type, f"{cls_name}.{attr}"


def test_node_tree_matches_table():
    for path, root_class, table, _ in STUBS:
        _check_attrs(table, _classes(_module(path)), root_class)


def test_schema_declaration():
    for path, root_class, _, schema_name in STUBS:
        decl = _ann_all(_module(path))
        assert decl.get(schema_name) == f"Final[ConfigSchema[{root_class}]]"
