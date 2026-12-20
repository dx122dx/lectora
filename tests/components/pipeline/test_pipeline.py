# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""pipeline 解析与类型链校验。"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from lectora.components.module import bundle as B
from lectora.components.module.policy import ParallelPolicy
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.module.pipeline import PipelineError, link_modules, parse_pipeline
from lectora.components.config.contracts import PipelineStepRaw
from lectora.components.pipeline.export import ensure_export_files
from tests.support import make_registry

# --------------------------------------------------------------------------- #
# parse_pipeline
# --------------------------------------------------------------------------- #

def test_parse_str_entries():
    assert parse_pipeline(["a", "b"]) == [("a", {}), ("b", {})]


def test_parse_dict_entries():
    assert parse_pipeline(
        [{"module": "a", "params": {"x": 1}}]
    ) == [("a", {"x": 1})]


def test_parse_mixed():
    out = parse_pipeline(
        ["a", {"module": "b", "params": {"n": 2}}]
    )
    assert out == [("a", {}), ("b", {"n": 2})]


def test_parse_missing_module_raises():
    with pytest.raises(PipelineError):
        parse_pipeline([{"params": {}}])


def test_parse_bad_item_raises():
    with pytest.raises(PipelineError):
        parse_pipeline([123])  # type: ignore[arg-type]


def test_parse_non_list_raises():
    with pytest.raises(PipelineError):
        parse_pipeline("a")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# link_modules
# --------------------------------------------------------------------------- #

def _mk(name: str, io: dict) -> Module:
    return Module(
        manifest=ModuleManifest(
            id=name, io=io, parallel=ParallelPolicy(mode="raw")),
        run=lambda b, c: None,
    )


def test_link_ok():
    a = _mk("a", {B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_PATH})
    b = _mk("b", {B.BUILTIN_PATH: B.BUILTIN_DONE})
    link_modules([a, b])   # 不抛异常即通过


def test_link_chapter_start_ok():
    a = _mk("a", {B.BUILTIN_CHAPTER: B.BUILTIN_EXPORTABLE})
    b = _mk("b", {B.BUILTIN_EXPORTABLE: B.BUILTIN_DONE})
    link_modules([a, b])


def test_link_empty_raises():
    with pytest.raises(PipelineError):
        link_modules([])


def test_link_wrong_start_raises():
    a = _mk("a", {B.BUILTIN_PATH: B.BUILTIN_DONE})
    with pytest.raises(PipelineError):
        link_modules([a])


def test_link_wrong_end_raises():
    a = _mk("a", {B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_PATH})
    with pytest.raises(PipelineError):
        link_modules([a])


def test_link_kind_mismatch_raises():
    a = _mk("a", {B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_PATH})
    b = _mk("b", {B.BUILTIN_DIRECTORY: B.BUILTIN_DONE})
    with pytest.raises(PipelineError):
        link_modules([a, b])


# --------------------------------------------------------------------------- #
# link_modules：分派策略的装配期校验
# --------------------------------------------------------------------------- #

def _par_mod(**manifest_kwargs) -> Module:
    manifest_kwargs.setdefault("parallel", ParallelPolicy(mode="raw"))
    return Module(
        manifest=ModuleManifest(
            id="m", io={B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_DONE},
            **manifest_kwargs),
        run=lambda b, c: None,
    )


def test_link_accepts_parallel_declaration():
    link_modules([_par_mod(parallel=ParallelPolicy(mode="parallel"))])


def test_link_accepts_raw_and_serial_even_if_exclusive():
    link_modules([_par_mod(parallel=ParallelPolicy(mode="raw",
                                                   exclusive=True))])
    link_modules([_par_mod(parallel=ParallelPolicy(mode="serial",
                                                   exclusive=True))])


def test_link_rejects_bad_parallel_mode():
    with pytest.raises(PipelineError, match="parallel.mode"):
        link_modules([_par_mod(parallel=ParallelPolicy(mode="self"))])  # type: ignore[arg-type]


def test_link_rejects_parallel_with_exclusive():
    with pytest.raises(PipelineError, match="exclusive"):
        link_modules([_par_mod(parallel=ParallelPolicy(mode="parallel",
                                                       exclusive=True))])


def test_link_rejects_negative_workers():
    with pytest.raises(PipelineError, match="workers"):
        link_modules([_par_mod(parallel=ParallelPolicy(mode="raw",
                                                       workers=-1))])


def test_module_view_exposes_parallel_policy():
    view = _par_mod(parallel=ParallelPolicy(mode="raw", workers=2,
                                            exclusive=True)) \
        .manifest.view()
    assert (view["parallel_mode"], view["parallel_workers"],
            view["parallel_exclusive"]) == ("raw", 2, True)
    assert "supports_parallel" not in view


# --------------------------------------------------------------------------- #
# run_steps：失败 / 中断回收 bundle 临时目录
# --------------------------------------------------------------------------- #

def _steps_ctx(tmp_path):
    from lectora.components.content.vfs import VFS
    from lectora.utils.http import default_http
    from lectora.components.module.context import ModuleContext
    return ModuleContext(vfs=VFS(tmp_path / "content"), http=default_http(),
                         registry=make_registry())


def _ns_mod(name: str, *, ns: str = B.BUILTIN_NAMESPACE, run=None) -> Module:
    return Module(
        manifest=ModuleManifest(id=name, io={}, namespace=ns,
                                parallel=ParallelPolicy(mode="raw")),
        run=run or (lambda b, c: None))


def _mkdtemp_work(prefix: str = "lgqm_steps_") -> Path:
    work = Path(tempfile.mkdtemp(prefix=prefix))
    (work / "x.md").write_text("x", encoding="utf-8")
    return work


class TestRunStepsCleanup:
    def test_failure_disposes_current_bundle(self, tmp_path):
        from lectora.components.pipeline.steps import run_steps
        work = _mkdtemp_work()

        def boom(bundle, ctx):
            raise RuntimeError("步失败")

        with pytest.raises(RuntimeError, match="步失败"):
            run_steps([(_ns_mod("boom", run=boom), {})], _steps_ctx(tmp_path),
                      initial=B.Bundle(data=work))
        assert not work.exists()

    def test_interrupt_disposes_current_bundle(self, tmp_path):
        from lectora.components.pipeline.steps import run_steps
        work = _mkdtemp_work()

        def boom(bundle, ctx):
            raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            run_steps([(_ns_mod("boom", run=boom), {})], _steps_ctx(tmp_path),
                      initial=B.Bundle(data=work))
        assert not work.exists()

    def test_failure_in_later_step_disposes_previous_output(self, tmp_path):
        """上一步成功产出临时目录、下一步失败 → 目录必须被回收。"""
        from lectora.components.pipeline.steps import run_steps
        work = _mkdtemp_work()

        def produce(bundle, ctx):
            return B.Bundle(data=work)

        def boom(bundle, ctx):
            raise RuntimeError("第二步失败")

        with pytest.raises(RuntimeError, match="第二步失败"):
            run_steps([(_ns_mod("produce", run=produce), {}),
                       (_ns_mod("boom", run=boom), {})],
                      _steps_ctx(tmp_path),
                      initial=B.Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))
        assert not work.exists()


# --------------------------------------------------------------------------- #
# ensure_export_files：终点补给（模块引用按 ns:bare 比较）
# --------------------------------------------------------------------------- #

class TestEnsureExportFiles:
    def test_appends_when_missing(self):
        out = ensure_export_files([{"module": "builtin:t", "params": {}}])
        assert out[-1] == "builtin:export-files"

    def test_bare_name_kept(self):
        """裸名（``export-files``）同样算终点，不重复补。"""
        pd: list[PipelineStepRaw] = [
            {"module": "t", "params": {}}, {"module": "export-files",
                                            "params": {}}]
        assert ensure_export_files(pd) == pd
        assert ensure_export_files(["export-files"]) == ["export-files"]

    def test_qualified_name_not_duplicated(self):
        """末步写全限定名时不能再补一步（否则 link_modules 判终点非法）。"""
        pd = [{"module": "builtin:t", "params": {}},
              "builtin:export-files"]
        assert ensure_export_files(pd) == pd

    def test_other_terminal_still_appended(self):
        out = ensure_export_files(["sudugu:done"])
        assert out == ["sudugu:done", "builtin:export-files"]

    def test_empty(self):
        assert ensure_export_files([]) == ["builtin:export-files"]


def _done() -> B.Bundle:
    """pipeline 必须以 builtin:done 终止：假模块的末步返回它。"""
    return B.Bundle(meta={"kind": B.BUILTIN_DONE})


class TestPluginView:
    """插件模块只拿收窄视图；内置模块拿完整 ctx。"""

    def test_plugin_sees_narrow_view(self, tmp_path):
        from lectora.components.pipeline.steps import run_steps
        seen: dict = {}

        def run(bundle, ctx):
            seen["type"] = type(ctx).__name__
            seen["vfs"] = hasattr(ctx, "vfs")
            seen["http"] = hasattr(ctx, "http")
            seen["lock"] = hasattr(ctx, "lock_dir")
            seen["out"] = hasattr(ctx, "out_dir")
            seen["params"] = dict(ctx.params)
            seen["reader"] = ctx.reader is not None
            return _done()

        run_steps([(_ns_mod("plug", ns="sudugu", run=run), {"a": 1})],
                  _steps_ctx(tmp_path))
        assert seen == {"type": "PluginContext", "vfs": False, "http": False,
                        "lock": False, "out": False, "params": {"a": 1},
                        "reader": True}

    def test_plugin_cannot_set_core_field(self, tmp_path):
        from lectora.components.pipeline.steps import run_steps

        def run(bundle, ctx):
            with pytest.raises(AttributeError, match="不提供"):
                ctx.vfs = object()
            return _done()

        run_steps([(_ns_mod("plug", ns="x", run=run), {})],
                  _steps_ctx(tmp_path))

    def test_builtin_sees_full_ctx(self, tmp_path):
        from lectora.components.pipeline.steps import run_steps
        seen: dict = {}

        def run(bundle, ctx):
            seen["vfs"] = hasattr(ctx, "vfs")
            seen["http"] = hasattr(ctx, "http")
            seen["lock"] = hasattr(ctx, "lock_dir")
            return _done()

        run_steps([(_ns_mod("b", run=run), {})], _steps_ctx(tmp_path))
        assert seen == {"vfs": True, "http": True, "lock": True}


class _RecSink:
    def __init__(self) -> None:
        self.events: list = []

    def __call__(self, p) -> None:
        self.events.append(p)


class TestRunStepsProgress:
    """外层 = 步骤 i/N（depth 0）；步骤内模块的进度落到 depth 1。"""

    def test_step_lane_and_outer_bar(self, tmp_path):
        from lectora.utils.console import Progress
        from lectora.components.pipeline.steps import run_steps

        rec = _RecSink()

        def run(bundle, ctx):
            ctx.progress(Progress(phase="download", done=1, total=2))
            return _done()

        ctx = _steps_ctx(tmp_path)
        ctx.progress = rec
        run_steps([(_ns_mod("a", run=run), {}),
                   (_ns_mod("b", run=run), {})], ctx)

        heads = [(p.phase, p.depth) for p in rec.events]
        assert ("progress", 0) in heads        # 外层总进度
        assert ("download", 1) in heads        # 模块进度被抬到子轨
        assert heads.count(("done", 1)) == 2   # 每步结束收掉子轨
        outer = [p for p in rec.events
                 if p.phase == "progress" and p.depth == 0]
        assert (outer[-1].done, outer[-1].total) == (2, 2)

    def test_progress_restored_after_run(self, tmp_path):
        from lectora.components.pipeline.steps import run_steps

        rec = _RecSink()
        ctx = _steps_ctx(tmp_path)
        ctx.progress = rec
        run_steps([(_ns_mod("a", run=lambda b, c: _done()), {})], ctx)
        assert ctx.progress is rec