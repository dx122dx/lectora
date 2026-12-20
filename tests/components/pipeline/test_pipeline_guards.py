# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""pipeline 入参守卫：八档装饰器的准入矩阵、kind / data 校验与可见性。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from lectora.components.module import bundle as B
from lectora.components.module.policy import ParallelPolicy
from lectora.components.content.model import Chapter
from lectora.components.module.bundle import Bundle, BundleGroup
from lectora.components.module.context import ModuleContext
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.pipeline.guards import (only_as_group, only_bundle, only_bundle_group,
                                 only_bundle_or_group, optional_as_group,
                                 optional_bundle, optional_bundle_group,
                                 optional_bundle_or_group)
from tests._paths import ROOT

# 守卫只读 bundle，不碰 ctx；这里给出占位以满足签名，避免为测试造 VFS / HttpHelper。
_CTX = cast(ModuleContext, None)


def _chapter(tag: str) -> Chapter:
    return Chapter.from_raw(tag, f"---\ntitle: {tag}\n---\n\ntext {tag}")


def _single(tag: str = "a") -> Bundle[Chapter]:
    """单数载体：data 是一个 Chapter。"""
    return Bundle(data=_chapter(tag), meta={"kind": B.BUILTIN_CHAPTER})


def _group(*tags: str) -> BundleGroup[Chapter]:
    return BundleGroup(items=[_single(t) for t in tags],
                       meta={"kind": B.BUILTIN_CHAPTER})


def _raw_group(*items: Any) -> BundleGroup[Any]:
    """故意构造违规组（项的 kind / 载荷 / 类型都不可信），交给守卫在运行时拦。"""
    return BundleGroup[Any](items=list(items))


def _carrier(kind: str):
    if kind == "none":
        return None
    if kind == "single":
        return _single("a")
    return _group("a", "b")


def _body(bundle, ctx):
    return bundle


# =========================================================================== #
# 泛型载体
# =========================================================================== #

class TestGenerics:
    def test_default_data_is_none(self):
        assert Bundle().data is None
        assert Bundle().meta == {}

    def test_group_exposes_items(self):
        group = _group("a", "b")
        assert [b.data.rel for b in group.items] == ["a", "b"]
        assert len(group) == 2
        assert group[1] is group.items[1]

    def test_group_meta_holds_batch_notes(self):
        group = BundleGroup(items=[_single("a")], meta={"targets": ["txt"]})
        assert group.meta["targets"] == ["txt"]

    def test_meta_parameterized_apart_from_data(self):
        """项级 meta 与组级 meta 各自参数化，互不约束。"""
        single = Bundle[int, dict[str, Any]](data=1, meta={"kind": "x"})
        group = BundleGroup[int, dict[str, Any]](items=[single], meta={"n": 1})
        assert single.meta["kind"] == "x"
        assert group.meta["n"] == 1

    def test_meta_default_is_per_instance(self):
        first, second = Bundle(data=1), Bundle(data=2)
        assert first.meta == {} and second.meta == {}
        assert first.meta is not second.meta

    def test_cleanup_removes_directory_and_clears_data(self, tmp_path):
        work = tmp_path / "staging"
        work.mkdir()
        bundle = Bundle(data=work)
        bundle.cleanup()
        assert not work.exists()
        assert bundle.data is None

    def test_cleanup_leaves_non_directory_payload(self):
        data = _chapter("a")
        bundle = Bundle(data=data)
        bundle.cleanup()
        assert bundle.data is data

    def test_group_cleanup_delegates_to_items(self, tmp_path):
        work = tmp_path / "staging"
        work.mkdir()
        group = BundleGroup(items=[Bundle(data=work), Bundle(data=None)])
        group.cleanup()
        assert not work.exists()
        assert [b.data for b in group.items] == [None, None]


# =========================================================================== #
# 准入矩阵：None / 单值 / 组 × 六档原样语义
# =========================================================================== #

@pytest.mark.parametrize("deco, carrier, ok", [
    pytest.param(only_bundle, "none", False, id="only_bundle-none"),
    pytest.param(only_bundle, "single", True, id="only_bundle-single"),
    pytest.param(only_bundle, "group", False, id="only_bundle-group"),
    pytest.param(only_bundle_group, "none", False, id="only_group-none"),
    pytest.param(only_bundle_group, "single", False, id="only_group-single"),
    pytest.param(only_bundle_group, "group", True, id="only_group-group"),
    pytest.param(only_bundle_or_group, "none", False, id="only_any-none"),
    pytest.param(only_bundle_or_group, "single", True, id="only_any-single"),
    pytest.param(only_bundle_or_group, "group", True, id="only_any-group"),
    pytest.param(optional_bundle, "none", True, id="optional-none"),
    pytest.param(optional_bundle, "single", True, id="optional-single"),
    pytest.param(optional_bundle, "group", False, id="optional-group"),
    pytest.param(optional_bundle_group, "none", True, id="optional_group-none"),
    pytest.param(optional_bundle_group, "single", False, id="optional_group-single"),
    pytest.param(optional_bundle_group, "group", True, id="optional_group-group"),
    pytest.param(optional_bundle_or_group, "none", True, id="optional_any-none"),
    pytest.param(optional_bundle_or_group, "single", True, id="optional_any-single"),
    pytest.param(optional_bundle_or_group, "group", True, id="optional_any-group"),
])
def test_admission_matrix(deco, carrier, ok):
    run = deco()(_body)
    value = _carrier(carrier)
    if ok:
        assert run(value, _CTX) is value
    else:
        with pytest.raises(RuntimeError):
            run(value, _CTX)


# =========================================================================== #
# 自动包组两档
# =========================================================================== #

class TestAsGroup:
    def test_single_is_wrapped_without_copying(self):
        single = _single("a")
        got = only_as_group(kind=B.BUILTIN_CHAPTER,
                            data=Chapter)(_body)(single, _CTX)
        assert isinstance(got, BundleGroup)
        assert got.items == [single]
        assert got.items[0] is single

    def test_group_passes_through(self):
        group = _group("a", "b")
        assert only_as_group()(_body)(group, _CTX) is group
        assert optional_as_group()(_body)(group, _CTX) is group

    def test_none_is_rejected(self):
        with pytest.raises(RuntimeError, match="实际收到 None"):
            only_as_group()(_body)(None, _CTX)

    def test_optional_none_passes(self):
        assert optional_as_group()(_body)(None, _CTX) is None

    def test_kind_checked_after_wrap(self):
        bad = Bundle(data=_chapter("a"), meta={"kind": B.BUILTIN_DONE})
        with pytest.raises(RuntimeError, match="实际 kind=builtin:done"):
            only_as_group(kind=B.BUILTIN_CHAPTER)(_body)(bad, _CTX)

    def test_group_item_checked_by_index(self):
        bad = BundleGroup(items=[
            _single("a"),
            Bundle(data=_chapter("b"), meta={"kind": B.BUILTIN_DONE}),
        ])
        with pytest.raises(RuntimeError, match="第 2 项"):
            only_as_group(kind=B.BUILTIN_CHAPTER)(_body)(bad, _CTX)

    def test_payload_checked_after_wrap(self):
        bad = Bundle(data={"link": "x"}, meta={"kind": B.BUILTIN_PATH})
        with pytest.raises(RuntimeError, match="实际 data 是 dict"):
            only_as_group(kind=B.BUILTIN_PATH, data=str)(_body)(bad, _CTX)


class TestErrorText:
    """报错文案：默认派生、msg 原样、组内定位。"""

    def test_none_is_named(self):
        with pytest.raises(RuntimeError, match="实际收到 None"):
            only_bundle()(_body)(None, _CTX)

    def test_group_into_single_step_is_named(self):
        with pytest.raises(RuntimeError, match="实际收到 BundleGroup"):
            only_bundle()(_body)(_group("a"), _CTX)

    def test_single_into_group_step_is_named(self):
        with pytest.raises(RuntimeError, match="实际收到单个 Bundle"):
            only_bundle_group()(_body)(_single("a"), _CTX)

    def test_label_derived_from_function_name(self):
        def _run_fill_chapters(bundle, ctx):
            return bundle

        with pytest.raises(RuntimeError) as exc:
            only_bundle(kind=B.BUILTIN_CHAPTER)(_run_fill_chapters)(None, _CTX)
        assert str(exc.value).startswith("fill-chapters 需要 chapter bundle")

    def test_msg_replaces_generated_text(self):
        def _boom(bundle, ctx):
            return bundle

        with pytest.raises(RuntimeError) as exc:
            only_bundle(kind=B.BUILTIN_CHAPTER, msg="自定义文案")(_boom)(None, _CTX)
        assert str(exc.value) == "自定义文案"

    def test_group_reports_item_index(self):
        bad = _raw_group(_single("a"),
                         Bundle(data={}, meta={"kind": B.BUILTIN_DONE}))
        with pytest.raises(RuntimeError, match="第 2 项"):
            only_bundle_group(kind=B.BUILTIN_CHAPTER)(_body)(bad, _CTX)

    def test_group_rejects_non_bundle_item(self):
        with pytest.raises(RuntimeError, match="不是 Bundle"):
            only_bundle_group()(_body)(_raw_group("oops"), _CTX)


# =========================================================================== #
# kind / 载荷校验
# =========================================================================== #

class TestKindAndPayload:
    def test_kind_mismatch_shows_actual(self):
        bundle = Bundle(data={}, meta={"kind": B.BUILTIN_DONE})
        with pytest.raises(RuntimeError, match="实际 kind=builtin:done"):
            only_bundle(kind=B.BUILTIN_CHAPTER)(_body)(bundle, _CTX)

    def test_missing_kind_shows_placeholder(self):
        with pytest.raises(RuntimeError, match=r"实际 kind=\(无\)"):
            only_bundle(kind=B.BUILTIN_CHAPTER)(_body)(Bundle(data={}), _CTX)

    def test_non_str_kind_treated_as_absent(self):
        """kind 只认字符串；其他形态按「无 kind」处理，不回显任意值。"""
        bundle = Bundle(data={}, meta={"kind": 7})
        with pytest.raises(RuntimeError, match=r"实际 kind=\(无\)"):
            only_bundle(kind=B.BUILTIN_CHAPTER)(_body)(bundle, _CTX)

    def test_payload_mismatch_shows_actual(self):
        with pytest.raises(RuntimeError, match="实际 data 是 dict"):
            only_bundle(data=list)(_body)(Bundle(data={}), _CTX)

    def test_parameterized_generic_checks_origin_only(self):
        run = only_bundle(data=dict[str, int])(_body)
        assert run(Bundle(data={}), _CTX).data == {}
        with pytest.raises(RuntimeError, match="实际 data 是 list"):
            run(Bundle(data=[]), _CTX)

    def test_class_tuple_spec(self):
        run = only_bundle(data=(list, dict))(_body)
        assert run(Bundle(data={}), _CTX).data == {}
        assert run(Bundle(data=[]), _CTX).data == []
        with pytest.raises(RuntimeError):
            run(Bundle(data="x"), _CTX)

    def test_union_spec(self):
        run = only_bundle(data=Path | str)(_body)
        assert run(Bundle(data=Path("x")), _CTX).data == Path("x")
        assert run(Bundle(data="x"), _CTX).data == "x"
        with pytest.raises(RuntimeError):
            run(Bundle(data=1), _CTX)

    def test_group_or_single_validates_each_item(self):
        bad = _raw_group(Bundle(data={}, meta={"kind": B.BUILTIN_DONE}))
        with pytest.raises(RuntimeError, match="第 1 项"):
            only_bundle_or_group(kind=B.BUILTIN_CHAPTER)(_body)(bad, _CTX)

    def test_spec_given_twice_rejected(self):
        with pytest.raises(TypeError, match="只能给一处"):
            only_bundle(list, data=list)

    def test_unsupported_spec_rejected(self):
        with pytest.raises(TypeError, match="只接受类"):
            only_bundle(data=1)(_body)


# =========================================================================== #
# 装配
# =========================================================================== #

class TestWiring:
    def test_wraps_preserves_name_and_doc(self):
        @only_bundle()
        def _run_probe(bundle, ctx):
            """probe doc."""
            return bundle

        assert _run_probe.__name__ == "_run_probe"
        assert _run_probe.__doc__ == "probe doc."

    def test_module_accepts_wrapped_run(self):
        @only_as_group(kind=B.BUILTIN_CHAPTER, data=Chapter)
        def _run_probe(group, ctx):
            return group

        mod = Module(
            manifest=ModuleManifest(id="probe", io={},
                                    parallel=ParallelPolicy(mode="raw")),
            run=_run_probe)
        got = mod.run(_single("a"), _CTX)
        assert isinstance(got, BundleGroup)
        assert got.items[0].data.rel == "a"


# =========================================================================== #
# 沙箱与惰性导入
# =========================================================================== #


class TestLazyExport:
    def test_importing_guards_skips_export_stack(self):
        root = ROOT
        code = ("import sys, lectora.components.pipeline.guards\n"
                "print(','.join(m for m in ('weasyprint', 'docx', 'ebooklib')\n"
                "               if m in sys.modules))")
        out = subprocess.run([sys.executable, "-c", code], cwd=root,
                             capture_output=True, text=True, check=True)
        assert out.stdout.strip() == ""

    def test_lazy_names_still_resolve(self):
        import lectora.components.pipeline as pipeline

        assert callable(pipeline.run_steps)
        assert pipeline.guards is sys.modules["lectora.components.pipeline.guards"]
        assert {"run_steps", "guards", "export"} <= set(dir(pipeline))
