# -*- coding: utf-8 -*-
"""Session：进程级唯一入口的作用域、惰性加载与收尾。

- ``Session.current()`` 未安装 → ``SessionError``（不给隐式默认）；
- ``session_scope`` 退出后恢复上一层（嵌套安全）；
- ``global_fallback`` 决定请求线程能否看到（HTTP server 需要，普通作用域不要）；
- 惰性：只碰 ``config`` / 目录代理不会建 VFS；``ctx`` / ``tasks`` 首次访问才建；
- ``close()`` 逆序执行且幂等。
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from src.core.config import AppConfig
from src.core.session import (Session, SessionError, install_session, reset_session,
                              session_scope)


def _make(tmp_path: Path, name: str = "c1") -> Session:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    return Session(AppConfig(root=root), load_plugins=False,
                   configure_logging=False)


def test_current_without_injection_raises(tmp_path):
    reset_session()
    with pytest.raises(SessionError):
        Session.current()
    assert Session.maybe_current() is None
    # 归还给 autouse 夹具的会话（它会在 finally 里 reset）——这里重新装一个空壳
    install_session(_make(tmp_path, "restore"))


def test_scope_enter_exit(tmp_path):
    sess = _make(tmp_path)
    install_session(_make(tmp_path, "outer"))
    with session_scope(sess) as got:
        assert got is sess
        assert Session.current() is sess
    assert Session.current() is not sess


def test_nested_scope_restores_outer(tmp_path):
    outer, inner = _make(tmp_path, "outer"), _make(tmp_path, "inner")
    with session_scope(outer):
        with session_scope(inner):
            assert Session.current() is inner
        assert Session.current() is outer


def test_install_is_process_scoped(tmp_path):
    sess = _make(tmp_path)
    assert install_session(sess) is not None
    assert Session.current() is sess


def test_thread_does_not_see_scoped_session(tmp_path):
    """普通作用域只切 contextvar：别的线程看不到。"""
    reset_session()                     # 去掉 autouse 夹具的进程级回退
    sess = _make(tmp_path, "main")
    seen: list = []

    def _read():
        seen.append(Session.maybe_current())

    with session_scope(sess):
        t = threading.Thread(target=_read)
        t.start()
        t.join()
        assert Session.current() is sess

    assert seen == [None]


def test_global_fallback_visible_to_thread(tmp_path):
    """CLI 模式：请求线程不继承 contextvar，靠进程级回退。"""
    sess = _make(tmp_path, "main")
    seen: list = []

    def _read():
        seen.append(Session.maybe_current())

    with session_scope(sess, global_fallback=True):
        t = threading.Thread(target=_read)
        t.start()
        t.join()

    assert seen == [sess]


def test_lazy_ctx_not_built_by_dir_access(tmp_path):
    sess = _make(tmp_path)
    assert sess._ctx is None
    assert sess.assets_dir == sess.config.snapshot.assets
    assert sess.tasks_dir == sess.config.snapshot.tasks.dir
    assert sess.lock_dir == sess.config.data_dir / "lock"
    assert sess._ctx is None                      # 目录代理不建 VFS


def test_ctx_built_on_first_access(tmp_path):
    sess = _make(tmp_path)
    assert sess._ctx is None
    ctx = sess.ctx
    assert ctx is sess.ctx                        # 只建一次
    assert ctx.vfs is sess.vfs
    assert ctx.lib is sess.lib


def test_close_is_idempotent_and_clears(tmp_path):
    sess = _make(tmp_path)
    sess.ctx
    calls: list[str] = []
    sess.register("a", lambda: calls.append("a"))
    sess.register("b", lambda: calls.append("b"))
    sess.close()
    sess.close()
    assert calls == ["b", "a"]                    # LIFO
    assert sess._ctx is None


def test_close_stops_sweeper_thread(tmp_path):
    """任务清理线程是「只启动、无停止」的老缺陷：close 必须把它停掉。"""
    sess = _make(tmp_path)
    sess.tasks.start_sweeper()
    assert any(t.name == "task-sweeper" and t.is_alive()
               for t in threading.enumerate())
    sess.close()
    assert not any(t.name == "task-sweeper" and t.is_alive()
                   for t in threading.enumerate())


def test_close_runs_even_if_one_teardown_fails(tmp_path):
    sess = _make(tmp_path)
    calls: list[str] = []

    def boom():
        raise RuntimeError("boom")

    sess.register("boom", boom)
    sess.register("ok", lambda: calls.append("ok"))
    sess.close()
    assert calls == ["ok"]


def test_teardown_sees_live_resources(tmp_path):
    """收尾期间资源仍可读：提前置空会让 teardown 在半关闭的 Session 上重建。"""
    sess = _make(tmp_path)
    ctx = sess.ctx
    seen: dict = {}
    sess.register("peek", lambda: seen.update(ctx=sess.ctx,
                                              sec=sess.security))
    sess.close()
    assert seen["ctx"] is ctx
    assert seen["sec"] is not None


def test_lazy_attrs_do_not_resurrect_after_close(tmp_path):
    """收尾后惰性属性一律 fail-fast：不会悄悄重建资源。"""
    sess = _make(tmp_path)
    sess.tasks
    sess.close()
    for name in ("ctx", "registry", "security", "tasks", "uri_registry"):
        with pytest.raises(SessionError):
            getattr(sess, name)


def test_sources_cached_until_reload(tmp_path):
    """sources 惰性加载并缓存；reload() 后重新读文件。"""
    sess = _make(tmp_path)
    data = sess.config.data_dir
    data.mkdir(parents=True, exist_ok=True)
    src = data / "sources.json"
    src.write_text('[{"id": "s1", "path": "A/"}]', encoding="utf-8")
    with session_scope(sess):
        assert [s.id for s in sess.sources()] == ["s1"]
        src.write_text('[{"id": "s1", "path": "A/"}, '
                       '{"id": "s2", "path": "B/"}]', encoding="utf-8")
        assert [s.id for s in sess.sources()] == ["s1"]       # 命中缓存
        sess.reload()
        assert [s.id for s in sess.sources()] == ["s1", "s2"]


def test_formats_error_cached_until_reload(tmp_path):
    """坏配置的 error 也被缓存；reload() 后恢复。"""
    sess = _make(tmp_path)
    data = sess.config.data_dir
    data.mkdir(parents=True, exist_ok=True)
    target = data / "exports.json"
    target.write_text("{", encoding="utf-8")
    with session_scope(sess):
        assert sess.formats_error() is not None
        assert sess.formats() == []
        target.write_text('[{"id": "txt"}]', encoding="utf-8")
        assert sess.formats_error() is not None                # 仍命中缓存
        sess.reload()
        assert sess.formats_error() is None
        fmt = sess.find_format("txt")
        assert fmt is not None and fmt["id"] == "builtin:txt"


def test_ctx_replace_does_not_copy_cache(tmp_path):
    """``AppContext.replace()`` 派生新环境时缓存不跟着复制。"""
    sess = _make(tmp_path)
    data = sess.config.data_dir
    data.mkdir(parents=True, exist_ok=True)
    src = data / "sources.json"
    src.write_text('[{"id": "s1", "path": "A/"}]', encoding="utf-8")
    with session_scope(sess):
        ctx = sess.ctx
        assert [s.id for s in ctx.sources()] == ["s1"]
        src.write_text('[{"id": "s1", "path": "A/"}, '
                       '{"id": "s2", "path": "B/"}]', encoding="utf-8")
        derived = ctx.replace()
        assert [s.id for s in derived.sources()] == ["s1", "s2"]
        assert [s.id for s in ctx.sources()] == ["s1"]        # 原环境不受影响


def test_tasks_close_waits_then_rejects(tmp_path):
    """停机：等在跑任务结束；之后 create 一律拒绝。"""
    sess = _make(tmp_path)
    mgr = sess.tasks
    done: list[str] = []
    task = mgr.create("unit", "k1", render=False)
    mgr.submit(task, lambda t: done.append("ran"))
    task.wait(5.0)
    sess.close()
    assert done == ["ran"]
    with pytest.raises(RuntimeError):
        mgr.create("unit", "k2", render=False)


def test_library_token_is_one_shot(tmp_path):
    """占位符身份只作装配输入：取一次即清空。"""
    sess = _make(tmp_path)
    marker = object()
    sess.set_library_token(marker)
    assert sess._take_library_token() is marker
    assert sess._take_library_token() is None


def test_library_token_rejected_after_env_built(tmp_path):
    sess = _make(tmp_path)
    sess.ctx
    with pytest.raises(SessionError):
        sess.set_library_token(object())


def test_resources_build_once_and_cache(tmp_path):
    """资源表：首次访问才建，之后命中同一对象。"""
    sess = _make(tmp_path)
    assert sess._resources == {}
    mgr = sess.tasks
    assert sess.tasks is mgr
    assert list(sess._resources) == ["tasks"]
    assert "security" not in sess._resources


def test_reload_does_not_build_resources(tmp_path):
    """reload 只作用在已建资源上，不触发构建。"""
    sess = _make(tmp_path)
    sess.reload()
    assert sess._resources == {}
