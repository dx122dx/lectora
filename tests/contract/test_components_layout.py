# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""组件域布局契约：Component 类统一在 ``<域>/component.py``，包入口不导入组件模块。"""
from __future__ import annotations

import ast
import os
import subprocess
import sys

from tests._paths import ROOT, SRC

COMPONENTS = SRC / "lectora" / "components"


def _domains() -> list:
    return sorted(p for p in COMPONENTS.iterdir()
                  if p.is_dir() and p.name != "__pycache__")


def test_each_domain_is_package_with_component_module():
    assert _domains()
    direct_files = {p.name for p in COMPONENTS.iterdir()
                    if p.is_file() and p.suffix == ".py"}
    assert direct_files == {"__init__.py"}
    for pkg in _domains():
        assert (pkg / "__init__.py").is_file(), pkg.name
        assert (pkg / "component.py").is_file(), pkg.name


def _last_name(expr: ast.expr) -> str | None:
    while isinstance(expr, (ast.Subscript, ast.Call)):
        expr = expr.value if isinstance(expr, ast.Subscript) else expr.func
    if isinstance(expr, ast.Attribute):
        return expr.attr
    if isinstance(expr, ast.Name):
        return expr.id
    return None


def test_component_classes_only_in_component_modules():
    declared: list[tuple[str, int]] = []
    for path in sorted(COMPONENTS.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for base in node.bases:
                if _last_name(base) == "Component":
                    rel = path.relative_to(COMPONENTS).as_posix()
                    declared.append((rel, node.lineno))
                    assert rel.endswith("/component.py"), (rel, node.lineno)
    assert declared
    found_domains = {rel.split("/", 1)[0] for rel, _ in declared}
    assert found_domains == {p.name for p in _domains()}


def test_component_decorators_only_in_component_modules():
    found: list[tuple[str, int]] = []
    for path in sorted(COMPONENTS.rglob("*.py")):
        if "__pycache__" in path.parts or path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for dec in node.decorator_list:
                if _last_name(dec) == "component":
                    rel = path.relative_to(COMPONENTS).as_posix()
                    found.append((rel, node.lineno))
                    assert rel.endswith("/component.py"), (rel, node.lineno)
    assert found


def test_package_inits_do_not_import_component_modules():
    for pkg in _domains():
        path = pkg / "__init__.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert module != "component", path
                assert not module.endswith(".component"), path
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    assert not alias.name.endswith("Component"), (path, alias.name)


def test_importing_domain_packages_registers_no_components():
    script = (
        "import importlib\n"
        "from pathlib import Path\n"
        "root = Path('src/lectora/components')\n"
        "for pkg in sorted(p for p in root.iterdir() "
        "if p.is_dir() and p.name != '__pycache__'):\n"
        "    importlib.import_module(f'lectora.components.{pkg.name}')\n"
        "from lectora.core.session.session import Session\n"
        "sess = Session(None)\n"
        "assert not sess._registry, sorted(c.__name__ for c in sess._registry)\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(SRC), env.get("PYTHONPATH", "")])
    proc = subprocess.run(
        [sys.executable, "-c", script], cwd=ROOT, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stdout + proc.stderr
