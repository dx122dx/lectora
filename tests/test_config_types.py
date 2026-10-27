# -*- coding: utf-8 -*-
"""ConfigType 适配器：JSON 形态（严格）与 CLI 形态（宽容）。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.core.config.adapters import (BOOL, FLOAT, INT, JSON, PATH, PATH_LIST,
                                      PATH_OPT, STR, FloatType, IntType)
from src.core.config.errors import ConfigAdaptFallback
from src.core.config.validation import proxied_tree_value
from src.sentinels import UNSET


class TestJsonForm:
    """``adapt`` 只认 JSON 形态：类型不对就抛信号，不静默强转。"""

    def test_str(self):
        assert STR.adapt("a", root=Path(".")) == "a"

    def test_str_rejects_other_types(self):
        with pytest.raises(ConfigAdaptFallback, match="需要字符串"):
            STR.adapt(1, root=Path("."))
        with pytest.raises(ConfigAdaptFallback, match="需要字符串"):
            STR.adapt(None, root=Path("."))

    def test_int(self):
        assert INT.adapt(7, root=Path(".")) == 7

    def test_int_rejects_text_and_bool(self):
        with pytest.raises(ConfigAdaptFallback, match="需要整数"):
            INT.adapt("7", root=Path("."))
        with pytest.raises(ConfigAdaptFallback, match="需要整数"):
            INT.adapt(True, root=Path("."))

    def test_float(self):
        assert FLOAT.adapt(1.5, root=Path(".")) == 1.5
        assert FLOAT.adapt(2, root=Path(".")) == 2.0

    def test_float_rejects_text_and_bool(self):
        with pytest.raises(ConfigAdaptFallback, match="需要数字"):
            FLOAT.adapt("1.5", root=Path("."))
        with pytest.raises(ConfigAdaptFallback, match="需要数字"):
            FLOAT.adapt(True, root=Path("."))

    def test_bool_accepts_only_bool(self):
        assert BOOL.adapt(True, root=Path(".")) is True
        assert BOOL.adapt(False, root=Path(".")) is False
        with pytest.raises(ConfigAdaptFallback, match="需要布尔值"):
            BOOL.adapt("true", root=Path("."))
        with pytest.raises(ConfigAdaptFallback, match="需要布尔值"):
            BOOL.adapt(1, root=Path("."))

    def test_json_object_and_array(self):
        assert JSON.adapt({"a": 1}, root=Path(".")) == {"a": 1}
        assert JSON.adapt([1], root=Path(".")) == [1]

    def test_json_rejects_text(self):
        with pytest.raises(ConfigAdaptFallback, match="需要 JSON"):
            JSON.adapt('{"a": 1}', root=Path("."))
        with pytest.raises(ConfigAdaptFallback, match="需要 JSON"):
            JSON.adapt("", root=Path("."))

    def test_json_deep_copies(self):
        src = {"a": [1]}
        out = JSON.adapt(src, root=Path("."))
        out["a"].append(2)
        assert src == {"a": [1]}

    def test_path(self, tmp_path: Path):
        assert PATH.adapt("a/b", root=tmp_path) == (tmp_path / "a/b").resolve()
        p = tmp_path / "abs"
        assert PATH.adapt(str(p), root=Path(".")) == p.resolve()

    def test_path_rejects_non_string(self):
        with pytest.raises(ConfigAdaptFallback, match="需要路径字符串"):
            PATH.adapt(123, root=Path("."))

    def test_optional_empty(self, tmp_path: Path):
        assert PATH_OPT.adapt("", root=tmp_path) is None
        assert PATH_OPT.adapt(None, root=tmp_path) is None

    def test_empty_rejected(self, tmp_path: Path):
        with pytest.raises(ConfigAdaptFallback, match="路径不能为空"):
            PATH.adapt("", root=tmp_path)

    def test_list_splits_on_pathsep(self, tmp_path: Path):
        raw = os.pathsep.join(["a", "b"])
        assert PATH_LIST.adapt(raw, root=tmp_path) == [
            (tmp_path / "a").resolve(), (tmp_path / "b").resolve()]

    def test_list_rejects_other_types(self):
        with pytest.raises(ConfigAdaptFallback, match="需要路径列表"):
            PATH_LIST.adapt({"a": 1}, root=Path("."))


class TestBounds:
    """越界：strict 抛信号并带上钳制值（替代值）；非 strict 直接钳。"""

    def test_int_min(self):
        with pytest.raises(ConfigAdaptFallback, match="不能小于 0") as ei:
            IntType(min=0).adapt(-1, root=Path("."))
        assert ei.value.value == 0
        assert ei.value.value is not UNSET

    def test_int_max(self):
        with pytest.raises(ConfigAdaptFallback, match="不能大于 64") as ei:
            IntType(max=64).adapt(65, root=Path("."))
        assert ei.value.value == 64

    def test_int_clamped_when_not_strict(self):
        assert IntType(min=0, strict=False).adapt(-5, root=Path(".")) == 0

    def test_int_boundary_ok(self):
        assert IntType(min=0, max=64).adapt(64, root=Path(".")) == 64

    def test_float_min(self):
        with pytest.raises(ConfigAdaptFallback, match="不能小于 0"):
            FloatType(min=0).adapt(-0.5, root=Path("."))

    def test_float_clamped_when_not_strict(self):
        assert FloatType(min=0, strict=False).adapt(-1.5, root=Path(".")) == 0


class TestCliForm:
    """``from_cli`` 是命令行通道：文本 → adapt 能接受的形态（宽容解析）。"""

    def test_str(self):
        assert STR.from_cli("a") == "a"

    def test_int(self):
        assert INT.from_cli("7") == 7
        with pytest.raises(ConfigAdaptFallback, match="需要整数"):
            INT.from_cli("soon")

    def test_float(self):
        assert FLOAT.from_cli("1.5") == 1.5
        with pytest.raises(ConfigAdaptFallback, match="需要数字"):
            FLOAT.from_cli("x")

    @pytest.mark.parametrize("raw", ["1", "true", "YES", "on", True])
    def test_bool_true(self, raw):
        assert BOOL.from_cli(raw) is True

    @pytest.mark.parametrize("raw", ["0", "false", "no", "off", False])
    def test_bool_false(self, raw):
        assert BOOL.from_cli(raw) is False

    def test_json_text(self):
        assert JSON.from_cli('{"a": 1}') == {"a": 1}

    def test_json_empty(self):
        assert JSON.from_cli("") == {}

    def test_json_invalid(self):
        with pytest.raises(ConfigAdaptFallback, match="需要 JSON 文本"):
            JSON.from_cli("{oops")

    def test_path(self):
        assert PATH.from_cli("a/b") == "a/b"

    def test_list(self):
        assert PATH_LIST.from_cli("a;b") == "a;b"


class TestProxiedTree:
    """``server.debug.proxied`` 的形态校验：节点只能是子树 / 名称来源 / 名单。"""

    def test_accepts_tree(self):
        tree = {"src": {"resource": {"uri": "__all__"},
                        "cli": ["main"]}}
        assert proxied_tree_value(tree) is tree

    def test_empty_top_level_is_allowed(self):
        # 默认值就是空对象：src 没有任何可用名字。
        assert proxied_tree_value({}) == {}

    @pytest.mark.parametrize("rule", [{}, [], "", 1, None, True])
    def test_rejects_bad_rule(self, rule):
        with pytest.raises(ConfigAdaptFallback):
            proxied_tree_value({"src": {"nope": rule}})

    def test_rejects_non_object_top(self):
        with pytest.raises(ConfigAdaptFallback, match="必须是对象"):
            proxied_tree_value([{"src": ["main"]}])

    def test_rejects_non_identifier(self):
        with pytest.raises(ConfigAdaptFallback):
            proxied_tree_value({"src": {"not a name": ["main"]}})
        with pytest.raises(ConfigAdaptFallback):
            proxied_tree_value({"src": {"webview": ["not a name"]}})
