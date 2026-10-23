# -*- coding: utf-8 -*-
"""ConfigType 适配器：类型转换与数值约束（min / max / strict）。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.core.config.adapters import (BOOL, FLOAT, INT, JSON, PATH, PATH_OPT,
                                      PATH_LIST, STR, FloatType, IntType)


class TestScalars:
    def test_str_none_is_empty(self):
        assert STR.adapt(None, root=Path(".")) == ""

    def test_int(self):
        assert INT.adapt("7", root=Path(".")) == 7

    def test_int_invalid(self):
        with pytest.raises(ValueError, match="需要整数"):
            INT.adapt("soon", root=Path("."))

    def test_float(self):
        assert FLOAT.adapt("1.5", root=Path(".")) == 1.5

    def test_float_invalid(self):
        with pytest.raises(ValueError, match="需要数字"):
            FLOAT.adapt("x", root=Path("."))

    @pytest.mark.parametrize("raw", ["1", "true", "YES", "on", True])
    def test_bool_true(self, raw):
        assert BOOL.adapt(raw, root=Path(".")) is True

    @pytest.mark.parametrize("raw", ["0", "false", "no", "off", False])
    def test_bool_false(self, raw):
        assert BOOL.adapt(raw, root=Path(".")) is False

    def test_json_text(self):
        assert JSON.adapt('{"a": 1}', root=Path(".")) == {"a": 1}

    def test_json_deep_copies(self):
        src = {"a": [1]}
        out = JSON.adapt(src, root=Path("."))
        out["a"].append(2)
        assert src == {"a": [1]}

    def test_json_empty(self):
        assert JSON.adapt("", root=Path(".")) == {}


class TestBounds:
    def test_int_min(self):
        with pytest.raises(ValueError, match="不能小于 0"):
            IntType(min=0).adapt(-1, root=Path("."))

    def test_int_max(self):
        with pytest.raises(ValueError, match="不能大于 64"):
            IntType(max=64).adapt(65, root=Path("."))

    def test_int_clamped_when_not_strict(self):
        assert IntType(min=0, strict=False).adapt(-5, root=Path(".")) == 0

    def test_int_boundary_ok(self):
        assert IntType(min=0, max=64).adapt(64, root=Path(".")) == 64

    def test_float_min(self):
        with pytest.raises(ValueError, match="不能小于 0"):
            FloatType(min=0).adapt(-0.5, root=Path("."))

    def test_float_clamped_when_not_strict(self):
        assert FloatType(min=0, strict=False).adapt(-1.5, root=Path(".")) == 0


class TestPaths:
    def test_relative(self, tmp_path: Path):
        assert PATH.adapt("a/b", root=tmp_path) == (tmp_path / "a/b").resolve()

    def test_absolute_untouched(self, tmp_path: Path):
        p = tmp_path / "abs"
        assert PATH.adapt(str(p), root=Path(".")) == p.resolve()

    def test_optional_empty(self, tmp_path: Path):
        assert PATH_OPT.adapt("", root=tmp_path) is None
        assert PATH_OPT.adapt(None, root=tmp_path) is None

    def test_empty_rejected(self, tmp_path: Path):
        with pytest.raises(ValueError, match="路径不能为空"):
            PATH.adapt("", root=tmp_path)

    def test_list_splits_on_pathsep(self, tmp_path: Path):
        raw = os.pathsep.join(["a", "b"])
        assert PATH_LIST.adapt(raw, root=tmp_path) == [
            (tmp_path / "a").resolve(), (tmp_path / "b").resolve()]

    def test_list_from_list(self, tmp_path: Path):
        assert PATH_LIST.adapt(["a"], root=tmp_path) == [
            (tmp_path / "a").resolve()]

    def test_labels(self):
        assert PATH.label == "path"
        assert PATH_OPT.label == "path_optional"
        assert PATH_LIST.label == "path_list"
        assert STR.label == "str"
        assert INT.label == "int"
        assert FLOAT.label == "float"
        assert BOOL.label == "bool"
        assert JSON.label == "json"

    def test_py_types(self):
        assert STR.py_type == "str"
        assert INT.py_type == "int"
        assert FLOAT.py_type == "float"
        assert BOOL.py_type == "bool"
        assert JSON.py_type == "dict[str, Any]"
        assert PATH.py_type == "Path"
        assert PATH_OPT.py_type == "Optional[Path]"
        assert PATH_LIST.py_type == "list[Path]"
