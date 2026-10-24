# -*- coding: utf-8 -*-
"""snapshot.pyi 守护：快照存根必须与 FIELDS 同步。

测试不调用生成器（tools/ 是开发期脚本），只按结构比对生成物。
"""
from __future__ import annotations

import ast
from pathlib import Path

from src.core.config import FIELDS

CONFIG_DIR = Path(__file__).resolve().parent.parent / "src" / "core" / "config"
SNAPSHOT_PYI = CONFIG_DIR / "snapshot.pyi"


def _module(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _ann_attrs(cls: ast.ClassDef) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in cls.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out[node.target.id] = ast.unparse(node.annotation)
    return out


class TestSnapshotStub:
    def test_snapshot_matches_fields(self):
        module = _module(SNAPSHOT_PYI)
        classes = {node.name: node for node in module.body
                   if isinstance(node, ast.ClassDef)}

        def check(table: dict, cls_name: str) -> None:
            cls = classes.get(cls_name)
            assert cls is not None, cls_name
            attrs = _ann_attrs(cls)
            for key, value in table.items():
                attr = key.replace("-", "_")
                assert attr in attrs, f"{cls_name}.{attr} 缺失"
                if isinstance(value, dict):
                    check(value, attrs[attr])
                else:
                    assert attrs[attr] == value.type.py_type, f"{cls_name}.{attr}"

        check(FIELDS, "ConfigSnapshot")

    def test_build_snapshot_declared(self):
        names = {node.name for node in _module(SNAPSHOT_PYI).body
                 if isinstance(node, ast.FunctionDef)}
        assert "build_snapshot" in names
