# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``run_steps`` 的组态分派：raw / serial / parallel、保序、失败回收、终止契约。"""
from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from lectora.components.content.vfs import VFS
from lectora.components.module import bundle as B
from lectora.utils.http import default_http
from tests.support import make_registry
from lectora.components.module.policy import ParallelPolicy
from lectora.components.module.context import ModuleContext
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.pipeline.steps import run_steps


def _ctx(tmp_path: Path) -> ModuleContext:
    return ModuleContext(vfs=VFS(tmp_path / "content"), http=default_http(),
                         registry=make_registry())


def _mod(name: str, run, *, ns: str = B.BUILTIN_NAMESPACE,
         io: dict | None = None,
         policy: ParallelPolicy | None = None) -> Module:
    return Module(
        manifest=ModuleManifest(
            id=name, io=io or {}, namespace=ns,
            parallel=policy or ParallelPolicy(mode="serial")),
        run=run)


def _done() -> B.Bundle:
    return B.Bundle(meta={"kind": B.BUILTIN_DONE})


def _chapter_bundle(tag: str) -> B.Bundle:
    ch = B.Chapter.from_raw(tag, f"---\ntitle: {tag}\n---\n\ntext {tag}")
    return B.Bundle(data=ch, meta={"kind": B.BUILTIN_CHAPTER})


def _group(*tags: str) -> B.BundleGroup:
    return B.BundleGroup(items=[_chapter_bundle(t) for t in tags],
                         meta={"kind": B.BUILTIN_CHAPTER})


def _sink() -> Module:
    """收尾步：整组自行处理，返回 done（pipeline 的终止契约）。"""
    return _mod("sink", lambda b, c: _done(),
                policy=ParallelPolicy(mode="raw"))


def _temp_bundle(prefix: str) -> tuple[B.Bundle, Path]:
    work = Path(tempfile.mkdtemp(prefix=prefix))
    (work / "x.md").write_text("x", encoding="utf-8")
    return B.Bundle(data=work, meta={"kind": B.BUILTIN_DIRECTORY}), work


class TestSerialDispatch:
    def test_default_policy_splits_group_in_order(self, tmp_path):
        seen: list = []

        def run(bundle, ctx):
            seen.append(bundle.data.rel)
            return bundle

        steps = [(_mod("produce", lambda b, c: _group("b", "a", "c")), {}),
                 (_mod("each", run), {}),
                 (_sink(), {})]
        run_steps(steps, _ctx(tmp_path),
                  initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

        assert seen == ["b", "a", "c"]        # 保原始顺序

    def test_branch_may_drop_or_expand(self, tmp_path):
        got: list = []

        def run(bundle, ctx):
            tag = bundle.data.rel
            if tag == "drop":
                return None
            if tag == "expand":
                return B.BundleGroup(items=[_chapter_bundle("x"),
                                            _chapter_bundle("y")],
                                     meta={"kind": B.BUILTIN_CHAPTER})
            return bundle

        def sink(bundle, ctx):
            assert isinstance(bundle, B.BundleGroup)
            got.extend(b.data.rel for b in bundle.items)
            return _done()

        run_steps([(_mod("produce", lambda b, c: _group("a", "drop", "expand",
                                                        "z")), {}),
                   (_mod("each", run), {}),
                   (_mod("sink", sink, policy=ParallelPolicy(mode="raw")), {})],
                  _ctx(tmp_path),
                  initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

        assert got == ["a", "x", "y", "z"]

    def test_raw_group_travels_through_multiple_steps(self, tmp_path):
        calls: list = []

        def passthrough(bundle, ctx):
            calls.append(len(bundle.items))
            return bundle

        raw = ParallelPolicy(mode="raw")
        steps = [(_mod("produce", lambda b, c: _group("a", "b")), {}),
                 (_mod("s1", passthrough, policy=raw), {}),
                 (_mod("s2", passthrough, policy=raw), {}),
                 (_sink(), {})]
        run_steps(steps, _ctx(tmp_path),
                  initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))
        assert calls == [2, 2]

    def test_plugin_branch_gets_narrow_view(self, tmp_path):
        views: list = []

        def run(bundle, ctx):
            views.append((type(ctx).__name__, hasattr(ctx, "vfs")))
            return bundle

        run_steps([(_mod("produce", lambda b, c: _group("a", "b")), {}),
                   (_mod("each", run, ns="plug"), {}),
                   (_sink(), {})],
                  _ctx(tmp_path),
                  initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))
        assert views == [("PluginContext", False), ("PluginContext", False)]


class TestRawDispatch:
    def test_raw_receives_whole_group(self, tmp_path):
        seen: list = []

        def run(bundle, ctx):
            seen.append(bundle)
            return _done()

        run_steps([(_mod("produce", lambda b, c: _group("a", "b")), {}),
                   (_mod("all", run, policy=ParallelPolicy(mode="raw")), {})],
                  _ctx(tmp_path),
                  initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

        assert len(seen) == 1
        assert isinstance(seen[0], B.BundleGroup)
        assert [b.data.rel for b in seen[0].items] == ["a", "b"]

    def test_raw_may_return_group_again(self, tmp_path):
        def shrink(bundle, ctx):
            return B.BundleGroup(items=list(bundle.items)[:1],
                                 meta={"kind": B.BUILTIN_CHAPTER})

        run_steps([(_mod("produce", lambda b, c: _group("a", "b")), {}),
                   (_mod("one", shrink, policy=ParallelPolicy(mode="raw")), {}),
                   (_sink(), {})],
                  _ctx(tmp_path),
                  initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))


class TestParallelDispatch:
    def test_preserves_order(self, tmp_path):
        got: list = []

        def run(bundle, ctx):
            tag = bundle.data.rel
            time.sleep(0.02 * (3 - int(tag)))
            return bundle

        def sink(bundle, ctx):
            got.extend(b.data.rel for b in bundle.items)
            return _done()

        run_steps([(_mod("produce", lambda b, c: _group("1", "2", "3")), {}),
                   (_mod("each", run,
                         policy=ParallelPolicy(mode="parallel", workers=3)), {}),
                   (_mod("sink", sink, policy=ParallelPolicy(mode="raw")), {})],
                  _ctx(tmp_path),
                  initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

        assert got == ["1", "2", "3"]

    def test_jobs_caps_concurrency(self, tmp_path):
        state = {"live": 0, "peak": 0}
        lock = threading.Lock()

        def run(bundle, ctx):
            with lock:
                state["live"] += 1
                state["peak"] = max(state["peak"], state["live"])
            time.sleep(0.03)
            with lock:
                state["live"] -= 1
            return bundle

        run_steps([(_mod("produce", lambda b, c: _group("1", "2", "3", "4")), {}),
                   (_mod("each", run,
                         policy=ParallelPolicy(mode="parallel", workers=0)), {}),
                   (_sink(), {})],
                  _ctx(tmp_path),
                  initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}),
                  jobs=2)

        assert state["peak"] == 2

    def test_conflicts_with_exclusive(self, tmp_path):
        with pytest.raises(ValueError, match="exclusive"):
            run_steps([(_mod("produce", lambda b, c: _group("a")), {}),
                       (_mod("each", lambda b, c: b,
                             policy=ParallelPolicy(mode="parallel",
                                                   exclusive=True)), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))


class TestShapeValidation:
    def test_bare_list_is_rejected(self, tmp_path):
        with pytest.raises(TypeError, match="BundleGroup"):
            run_steps([(_mod("produce", lambda b, c: _group("a")), {}),
                       (_mod("bad", lambda b, c: [b]), {}),
                       (_sink(), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

    def test_group_item_must_be_bundle(self, tmp_path):
        with pytest.raises(TypeError, match="不是 Bundle"):
            run_steps([(_mod("produce",
                             lambda b, c: B.BundleGroup(
                                 items=[object()])), {}),  # type: ignore[list-item]
                       (_sink(), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

    def test_empty_group_is_an_error(self, tmp_path):
        with pytest.raises(ValueError, match="组为空"):
            run_steps([(_mod("produce", lambda b, c: _group("a")), {}),
                       (_mod("drop", lambda b, c: None), {}),
                       (_sink(), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

    def test_output_kind_validated_per_element(self, tmp_path):
        def bad(bundle, ctx):
            # chapter 的 data 必须是单个 Chapter；分支产出坏的也要当场报错
            return B.Bundle(data="oops", meta={"kind": B.BUILTIN_CHAPTER})

        with pytest.raises(ValueError, match="校验失败"):
            run_steps([(_mod("produce", lambda b, c: _group("a")), {}),
                       (_mod("each", bad,
                             io={B.BUILTIN_CHAPTER: B.BUILTIN_CHAPTER}), {}),
                       (_sink(), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))


class TestTermination:
    def test_none_is_not_termination(self, tmp_path):
        with pytest.raises(ValueError, match="未以"):
            run_steps([(_mod("noop", lambda b, c: None), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

    def test_other_kind_is_not_termination(self, tmp_path):
        with pytest.raises(ValueError, match="builtin:done"):
            run_steps([(_mod("chapters", lambda b, c: _chapter_bundle("a")), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

    def test_group_is_not_termination(self, tmp_path):
        with pytest.raises(ValueError, match="BundleGroup"):
            run_steps([(_mod("produce", lambda b, c: _group("a")), {}),
                       (_mod("each", lambda b, c: b), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

    def test_done_bundle_returned_as_is(self, tmp_path):
        mine = _done()
        got = run_steps([(_mod("sink", lambda b, c: mine), {})],
                        _ctx(tmp_path),
                        initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))
        assert got is mine


class TestBranchFailureCleanup:
    def test_serial_failure_disposes_all_inputs(self, tmp_path):
        bundles = []
        works = []
        for i in range(3):
            b, w = _temp_bundle(f"grp_ser_{i}_")
            bundles.append(b)
            works.append(w)

        def run(bundle, ctx):
            if bundle is bundles[1]:
                raise RuntimeError("branch boom")
            return bundle

        with pytest.raises(RuntimeError, match="branch boom"):
            run_steps([(_mod("produce", lambda b, c: B.BundleGroup(bundles)), {}),
                       (_mod("each", run), {}),
                       (_sink(), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

        assert not any(w.exists() for w in works)

    def test_parallel_failure_disposes_inputs_and_outputs(self, tmp_path):
        works: list[Path] = []
        bundles = []
        for i in range(2):
            b, w = _temp_bundle(f"grp_par_{i}_")
            bundles.append(b)
            works.append(w)
        produced, produced_dir = _temp_bundle("grp_par_out_")

        def run(bundle, ctx):
            if bundle is bundles[1]:
                raise RuntimeError("branch boom")
            return produced

        with pytest.raises(RuntimeError, match="branch boom"):
            run_steps([(_mod("produce", lambda b, c: B.BundleGroup(bundles)), {}),
                       (_mod("each", run,
                             policy=ParallelPolicy(mode="parallel", workers=2)),
                        {}),
                       (_sink(), {})],
                      _ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

        assert not any(w.exists() for w in works)
        assert not produced_dir.exists()


class TestBuiltinSinks:
    """update-library / export-files 是普通模块：吃组并按自己语义汇总。"""

    def test_update_library_writes_whole_group(self, tmp_path):
        from lectora.components.module.registry import ModuleRegistry

        ctx = _ctx(tmp_path)
        out = run_steps([(_mod("produce", lambda b, c: _group("a", "b")), {}),
                         (ModuleRegistry().get("builtin:update-library"), {})],
                        ctx,
                        initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

        assert out.meta["kind"] == B.BUILTIN_DONE
        assert out.meta["n_md"] == 2
        assert ctx.vfs.read("a") is not None
        assert ctx.vfs.read("b") is not None

    def test_export_files_aggregates_group(self, tmp_path):
        from lectora.components.module.registry import ModuleRegistry

        def produce(bundle, ctx):
            return B.BundleGroup(items=[
                B.Bundle(data=_item("a.txt"),
                         meta={"kind": B.BUILTIN_EXPORTABLE}),
                B.Bundle(data=_item("b.txt"),
                         meta={"kind": B.BUILTIN_EXPORTABLE}),
            ], meta={"kind": B.BUILTIN_EXPORTABLE})

        ctx = _ctx(tmp_path)
        ctx.out_dir = tmp_path / "out"
        out = run_steps([(_mod("produce", produce), {}),
                         (ModuleRegistry().get("builtin:export-files"), {})],
                        ctx,
                        initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))

        assert [Path(p).name for p in out.meta["files"]] == ["a.txt", "b.txt"]

    def test_export_files_rejects_duplicate_across_branches(self, tmp_path):
        from lectora.components.module.registry import ModuleRegistry

        def produce(bundle, ctx):
            same = _item("same.txt")
            return B.BundleGroup(items=[
                B.Bundle(data=same, meta={"kind": B.BUILTIN_EXPORTABLE}),
                B.Bundle(data=same, meta={"kind": B.BUILTIN_EXPORTABLE}),
            ], meta={"kind": B.BUILTIN_EXPORTABLE})

        ctx = _ctx(tmp_path)
        ctx.out_dir = tmp_path / "out"
        with pytest.raises(RuntimeError, match="重复文件名"):
            run_steps([(_mod("produce", produce), {}),
                       (ModuleRegistry().get("builtin:export-files"), {})],
                      ctx,
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))


def _item(name: str) -> B.ExportItem:
    def write(path: Path) -> None:
        Path(path).write_text("x", encoding="utf-8")

    return B.ExportItem(name, write)


class TestSourceScheduling:
    """源级并发判定读策略的 exclusive。"""

    def _source(self) -> Any:
        return {"id": "s", "pipeline": []}

    def test_exclusive_blocks_source_parallelism(self, monkeypatch):
        import lectora.components.pipeline.source as src_mod

        monkeypatch.setattr(src_mod, "build_steps", lambda d, modules=None: [
            (_mod("m", lambda b, c: None,
                  policy=ParallelPolicy(mode="serial", exclusive=True)), {})])
        assert src_mod._can_parallel(self._source()) is False

    def test_default_policy_allows_source_parallelism(self, monkeypatch):
        import lectora.components.pipeline.source as src_mod

        monkeypatch.setattr(src_mod, "build_steps", lambda d, modules=None: [
            (_mod("m", lambda b, c: None), {})])
        assert src_mod._can_parallel(self._source()) is True
