# -*- coding: utf-8 -*-
"""日志作用域标签（lectora/core/log_scope.py）：作用域栈、消息前缀、跨线程继承。

覆盖：无作用域不加前缀 / 单层 / 嵌套 ``a/b/c`` / 空标签沿用外层 /
相邻同名不重复 / 异常退出还原 / ``%`` 参数日志不被二次格式化 /
同一条 record 经多个 handler 只前缀一次 / ``install`` 幂等 /
``spawn`` 继承调用方栈且互不干扰。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from lectora.components.content.vfs import VFS
from lectora.components.module import bundle as B
from lectora.utils.http import default_http
from tests.support import make_registry
from lectora.utils.log_scope import (current_tag, current_tags, install, spawn,
                                tag_scope)
from lectora.utils.log_scope import _TagFilter  # noqa: PLC2701  （白盒：验证去重）
from lectora.components.module.policy import ParallelPolicy
from lectora.components.module.bundle import Bundle
from lectora.components.module.context import ModuleContext
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.pipeline.steps import run_steps


def _record(msg: str = "hello", args=None) -> logging.LogRecord:
    return logging.LogRecord(
        name="reader.builtins.fetch", level=logging.DEBUG, pathname=__file__,
        lineno=1, msg=msg, args=args, exc_info=None)


def _filtered(msg: str = "hello", args=None) -> str:
    rec = _record(msg, args)
    _TagFilter().filter(rec)
    return rec.getMessage()


# --------------------------------------------------------------------------- #
# 作用域栈
# --------------------------------------------------------------------------- #

def test_no_scope_has_no_prefix():
    assert current_tag() == ""
    assert current_tags() == ()
    assert _filtered() == "hello"


def test_single_scope():
    with tag_scope("ns:name"):
        assert current_tag() == "ns:name"
        assert _filtered() == "[ns:name] hello"
    assert current_tag() == ""


def test_nested_scope_joins_with_slash():
    with tag_scope("outer"):
        with tag_scope("inner"):
            assert current_tags() == ("outer", "inner")
            assert _filtered() == "[outer/inner] hello"
        assert current_tag() == "outer"
    assert current_tag() == ""


def test_empty_tag_keeps_outer():
    with tag_scope("outer"):
        with tag_scope(""):
            assert current_tag() == "outer"
        assert current_tag() == "outer"


def test_adjacent_same_tag_not_duplicated():
    with tag_scope("a"):
        with tag_scope("a"):
            assert current_tags() == ("a",)
        with tag_scope("b"):
            with tag_scope("a"):
                assert current_tag() == "a/b/a"
                assert _filtered() == "[a/b/a] hello"


def test_scope_restored_on_exception():
    with tag_scope("outer"):
        try:
            with tag_scope("inner"):
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        assert current_tag() == "outer"
    assert current_tag() == ""


def test_blank_tag_is_stripped():
    with tag_scope("  ns:name  "):
        assert current_tags() == ("ns:name",)


# --------------------------------------------------------------------------- #
# 消息前缀
# --------------------------------------------------------------------------- #

def test_percent_args_not_formatted_twice():
    with tag_scope("ns:name"):
        assert _filtered("章节 %d/%d", (3, 9)) == "[ns:name] 章节 3/9"


def test_prefix_applied_once_per_record():
    """一条 record 可能经过多个 handler（终端 + 文件）。"""
    rec = _record()
    f = _TagFilter()
    with tag_scope("a"):
        assert f.filter(rec) is True
        assert f.filter(rec) is True
    assert rec.getMessage() == "[a] hello"


def test_install_is_idempotent():
    logger = logging.getLogger("reader")
    handler = logging.StreamHandler()
    logger.addHandler(handler)
    try:
        install()
        install()
        assert sum(1 for f in handler.filters
                   if isinstance(f, _TagFilter)) == 1
    finally:
        logger.removeHandler(handler)
        handler.close()


# --------------------------------------------------------------------------- #
# 跨线程
# --------------------------------------------------------------------------- #

def test_spawn_inherits_scope():
    got: list[str] = []
    done = threading.Event()

    def _worker() -> None:
        got.append(current_tag())
        with tag_scope("inner"):
            got.append(current_tag())
        got.append(current_tag())
        done.set()

    with tag_scope("outer"):
        spawn(_worker, name="lgqm-tag-test")
        assert done.wait(5)
        # 父线程不受子线程的进出影响
        assert current_tag() == "outer"
    assert got == ["outer", "outer/inner", "outer"]


def test_spawn_passes_args_and_thread_stays_isolated():
    seen: list[tuple] = []
    done = threading.Event()

    def _worker(a: int, *, b: int) -> None:
        seen.append((a, b, current_tag()))
        done.set()

    with tag_scope("outer"):
        t = spawn(_worker, 1, b=2, name="lgqm-tag-args")
        assert t.join(5) is None
        assert seen == [(1, 2, "outer")]


def test_plain_thread_does_not_inherit():
    """不经 ``spawn`` 的线程不继承标签（标签不隐式泄漏）。"""
    seen: list[str] = []
    done = threading.Event()

    def _worker() -> None:
        seen.append(current_tag())
        done.set()

    with tag_scope("outer"):
        threading.Thread(target=_worker, daemon=True).start()
        assert done.wait(5)
    assert seen == [""]


# --------------------------------------------------------------------------- #
# pipeline 接线：run_steps 按 ctx 身份自动进入作用域
# --------------------------------------------------------------------------- #

def _probe_module(seen: list[str]) -> Module:
    def _run(bundle, ctx):
        seen.append(current_tag())
        with tag_scope("sub"):
            seen.append(current_tag())     # 嵌套：源 → 源里的子执行
        return Bundle(meta={"kind": B.BUILTIN_DONE})

    return Module(
        manifest=ModuleManifest(
            id="probe",
            io={B.BUILTIN_UPDATE_REQUEST: B.BUILTIN_DONE},
            parallel=ParallelPolicy(mode="raw"),
        ),
        run=_run,
    )


def _run_one_step(ctx: ModuleContext, seen: list[str]) -> None:
    run_steps([(_probe_module(seen), {})], ctx,
              initial=Bundle(meta={"kind": B.BUILTIN_UPDATE_REQUEST}))


def test_run_steps_enters_scope_from_ctx(tmp_path: Path):
    seen: list[str] = []
    ctx = ModuleContext(vfs=VFS(tmp_path), http=default_http(), registry=make_registry(),
                        source_ns="ns", source_name="name")
    _run_one_step(ctx, seen)
    assert seen == ["ns:name", "ns:name/sub"]
    assert current_tag() == ""


def test_run_steps_empty_namespace_is_builtin(tmp_path: Path):
    seen: list[str] = []
    ctx = ModuleContext(vfs=VFS(tmp_path), http=default_http(), registry=make_registry(),
                        source_ns="", source_name="name")
    _run_one_step(ctx, seen)
    assert seen[0] == "builtin:name"


def test_run_steps_without_source_has_no_tag(tmp_path: Path):
    seen: list[str] = []
    ctx = ModuleContext(vfs=VFS(tmp_path), http=default_http(), registry=make_registry(),
                        source_ns="ns", source_name="")
    _run_one_step(ctx, seen)
    assert seen[0] == ""
