# -*- coding: utf-8 -*-
"""AppContext：进程级环境的作用域、隔离与 fail-fast 语义。

- ``current()`` 未注入 → ``AppContextError``（不给隐式默认）；
- ``app_context()`` 退出后恢复上一层（嵌套安全）；
- 并发（线程）之间互不见对方的设置。
"""
from __future__ import annotations

import threading

import pytest

from src.core.app_context import (AppContext, AppContextError, app_context,
                                  install_app_context, reset_app_context)
from src.core.config import AppConfig
from src.content.library import Library
from src.content.vfs import VFS


@pytest.fixture
def _clean():
    reset_app_context()
    yield
    reset_app_context()


def _make(tmp_path, name: str = "c1") -> AppContext:
    root = tmp_path / name / "content"
    root.mkdir(parents=True, exist_ok=True)
    vfs = VFS(root)
    lib = Library.__new__(Library)          # 只做占位，不跑 __init__
    return AppContext(
        data_dir=tmp_path / name / "data",
        assets_dir=tmp_path / name / "assets",
        lock_dir=tmp_path / name / "data" / "lock",
        tasks_dir=tmp_path / name / "tasks",
        vfs=vfs, lib=lib, config=AppConfig(root=tmp_path / name),
    )


def test_current_without_injection_raises(_clean):
    with pytest.raises(AppContextError):
        AppContext.current()
    assert AppContext.maybe_current() is None


def test_scope_enter_exit(tmp_path, _clean):
    ctx = _make(tmp_path)
    with app_context(ctx) as got:
        assert got is ctx
        assert AppContext.current() is ctx
    assert AppContext.maybe_current() is None


def test_nested_scope_restores_outer(tmp_path, _clean):
    outer, inner = _make(tmp_path, "outer"), _make(tmp_path, "inner")
    with app_context(outer):
        with app_context(inner):
            assert AppContext.current() is inner
        assert AppContext.current() is outer


def test_install_is_process_scoped(tmp_path, _clean):
    ctx = _make(tmp_path)
    assert install_app_context(ctx) is ctx
    assert AppContext.current() is ctx


def test_thread_isolation(tmp_path, _clean):
    ctx = _make(tmp_path, "main")
    seen: list = []

    def _read():
        seen.append(AppContext.maybe_current())

    with app_context(ctx):
        t = threading.Thread(target=_read)
        t.start()
        t.join()
        assert AppContext.current() is ctx

    assert seen == [None]


def test_path_fields_normalized(tmp_path):
    ctx = _make(tmp_path)
    assert isinstance(ctx.data_dir, type(tmp_path))
    assert ctx.lock_dir == ctx.data_dir / "lock"


def test_replace_lib(tmp_path):
    ctx = _make(tmp_path)
    other = Library.__new__(Library)
    new = ctx.replace_lib(other)
    assert new.lib is other
    assert new.vfs is ctx.vfs
    assert ctx.lib is not other


def test_sources_cached_until_reload(tmp_path, _clean):
    """sources 惰性加载并缓存；reload() 后重新读文件。"""
    ctx = _make(tmp_path)
    data = ctx.config.data_dir
    data.mkdir(parents=True, exist_ok=True)
    src = data / "sources.json"
    src.write_text('[{"id": "s1", "path": "A/"}]', encoding="utf-8")

    assert [s.id for s in ctx.sources()] == ["s1"]

    src.write_text('[{"id": "s1", "path": "A/"}, '
                   '{"id": "s2", "path": "B/"}]', encoding="utf-8")
    assert [s.id for s in ctx.sources()] == ["s1"]       # 命中缓存

    ctx.reload()
    assert [s.id for s in ctx.sources()] == ["s1", "s2"]


def test_formats_error_then_reload(tmp_path, _clean):
    """配置坏掉时 error 被缓存下来，reload() 后恢复。"""
    ctx = _make(tmp_path)
    data = ctx.config.data_dir
    data.mkdir(parents=True, exist_ok=True)
    target = data / "exports.json"
    target.write_text("{", encoding="utf-8")

    assert ctx.formats_error() is not None
    assert ctx.formats() == []

    target.write_text('[{"id": "txt"}]', encoding="utf-8")
    ctx.reload()
    assert ctx.formats_error() is None
    fmt = ctx.find_format("txt")
    assert fmt is not None and fmt["id"] == "builtin:txt"
