# -*- coding: utf-8 -*-
"""沙箱：编译期放宽、运行期逃逸黑名单、模块名单。"""
from __future__ import annotations

import sys

import pytest

from src.sandbox import (SandboxImporter, build_namespace, compile_module,
                         safe_getattr)
from src.sandbox.defaults import default_modules
from src.sandbox.namespace import SandboxAttributeError
from src.sandbox.policy import SandboxSyntaxError


def _run(source: str, tree=None) -> dict:
    importer = SandboxImporter(tree if tree is not None else default_modules())
    namespace = build_namespace(importer)
    namespace["__name__"] = "probe"
    namespace["__package__"] = ""
    exec(compile_module(source, "<test>"), namespace)
    return namespace


class TestPolicy:
    """插件常见写法要能过编译；底座名字与 import * 继续拒绝。"""

    def test_plugin_shapes_compile(self):
        ns = _run(
            "from __future__ import annotations\n"
            "class A:\n"
            "    def __init__(self, v: int) -> None:\n"
            "        self._v = v\n"
            "    def get(self) -> int:\n"
            "        return self._v\n"
            "    def bump(self) -> None:\n"
            "        self._v += 1\n"
            "a = A(1)\n"
            "a.bump()\n"
            "result = a.get()\n")
        assert ns["result"] == 2

    def test_star_import_rejected(self):
        with pytest.raises(SandboxSyntaxError):
            compile_module("from math import *")

    def test_builtins_name_rejected(self):
        with pytest.raises(SandboxSyntaxError):
            compile_module("x = __builtins__")

    def test_frame_attr_rejected_at_compile(self):
        with pytest.raises(SandboxSyntaxError):
            compile_module("def f(g):\n    return g.gi_frame\n")


class TestEscape:
    """能拿回类型 / 函数 / 帧的三个入口都必须断掉。"""

    @pytest.mark.parametrize("expr", [
        "result = (1).__class__",
        "result = object.__subclasses__()",
        "result = getattr(1, '__class__')",
        "result = ().__class__.__mro__",
        "result = (1).__dict__",
    ])
    def test_attribute_escape_blocked(self, expr):
        with pytest.raises(SandboxAttributeError):
            _run(expr)

    def test_unknown_dunder_blocked(self):
        with pytest.raises(AttributeError):
            safe_getattr(object(), "__reduce_ex__")

    def test_import_of_hidden_module_rejected(self):
        with pytest.raises(ImportError) as exc:
            _run("import os")
        assert "sandbox.proxied" in str(exc.value)

    def test_import_from_hidden_name_rejected(self):
        tree = {"src": {"core": {"types": ["Bundle"]}}}
        with pytest.raises(ImportError) as exc:
            _run("from src.core.types import register", tree)
        assert "本层可用" in str(exc.value)


class TestModules:
    def test_plain_module_allowed(self):
        ns = _run("import math\nresult = math.sqrt(9)")
        assert ns["result"] == 3.0

    def test_name_list_allows_stdlib(self):
        ns = _run("import re\nresult = re.compile('a').pattern",
                  {"re": ["compile"]})
        assert ns["result"] == "a"

    def test_module_object_names_are_hidden(self):
        """``calendar.sys`` 这类名字是模块对象，不能顺着名单梯子爬出去。"""
        with pytest.raises(ImportError):
            _run("import calendar\nresult = calendar.sys", {"calendar": ["sys"]})

    def test_safe_list_only(self):
        ns = _run("from typing import Any\nresult = Any", {"typing": ["Any"]})
        assert ns["result"] is not None

    def test_safe_list_blocks_others(self):
        with pytest.raises(ImportError):
            _run("from typing import get_type_hints", {"typing": ["Any"]})

    def test_future_is_allowed(self):
        ns = _run("from __future__ import annotations\nresult = 1", {})
        assert ns["result"] == 1

    def test_submodule_needs_rule(self):
        with pytest.raises(ImportError):
            _run("import urllib.request", {"urllib": {"parse": "__safe__"}})

    def test_relative_import_without_loader_rejected(self):
        with pytest.raises(ImportError):
            _run("from . import x", {})


class TestMarks:
    """``@safe`` 与模块级 ``__safe__`` 是同一份名单。"""

    def test_safe_decorator_registers_name(self):
        from src.sandbox import is_safe, safe, safe_names

        @safe
        def _probe_helper():
            return 1

        assert is_safe(_probe_helper)
        assert "_probe_helper" in safe_names(sys.modules[__name__])

    def test_safe_names_ignores_bad_value(self):
        from src.sandbox import safe_names

        class _Box:
            __safe__ = "not-a-list"

        assert safe_names(_Box()) == []


class TestBypassChannels:
    """不走 `_getattr_` 的读属性通道也要堵住。"""

    def test_string_formatter_get_field_blocked(self):
        with pytest.raises(SandboxAttributeError):
            _run("import string\n"
                 "f = string.Formatter()\n"
                 "result = f.get_field('0.__class__', [1], {})")

    def test_str_format_blocked(self):
        with pytest.raises(SandboxAttributeError):
            _run("result = '{0.__class__}'.format(1)")

    def test_argparse_filetype_not_in_list(self):
        with pytest.raises(ImportError):
            _run("from argparse import FileType")

    def test_argparse_parser_allowed(self):
        ns = _run("import argparse\nresult = argparse.ArgumentParser")
        assert ns["result"] is not None

    def test_host_private_field_blocked(self):
        with pytest.raises(SandboxAttributeError):
            _run("from src.module.context import PluginContext\n"
                 "result = PluginContext.__dict__")
