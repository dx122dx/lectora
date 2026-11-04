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
from typing import TYPE_CHECKING, cast

import pytest

from tests.support import make_config, make_session
from lectora.components.config import AppConfig
from lectora.core.session import (Session, SessionError, install_session, reset_session,
                              session_scope)

if TYPE_CHECKING:
    from lectora.components.security import TokenLike


def _make(tmp_path: Path, name: str = "c1") -> Session:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    return make_session(root)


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


def test_dir_access_does_not_build_library(tmp_path):
    sess = _make(tmp_path)
    assert sess.paths.assets_dir == sess.config.snapshot.assets
    assert sess.paths.tasks_dir == sess.config.snapshot.tasks.dir
    assert sess.paths.lock_dir == sess.paths.data_dir / "lock"
    assert "library" not in sess._resources       # 目录访问不建 VFS


def test_library_built_on_first_access(tmp_path):
    sess = _make(tmp_path)
    assert "library" not in sess._resources
    lib = sess.library
    assert lib is sess.library                    # 只建一次
    assert lib.vfs is sess.library.vfs


def test_close_is_idempotent_and_clears(tmp_path):
    sess = _make(tmp_path)
    sess.library
    calls: list[str] = []
    sess.register("a", lambda: calls.append("a"))
    sess.register("b", lambda: calls.append("b"))
    sess.close()
    sess.close()
    assert calls == ["b", "a"]                    # LIFO
    assert sess._resources == {}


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
    lib = sess.library
    seen: dict = {}
    sess.register("peek", lambda: seen.update(lib=sess.library,
                                              sec=sess.security))
    sess.close()
    assert seen["lib"] is lib
    assert seen["sec"] is not None


def test_lazy_attrs_do_not_resurrect_after_close(tmp_path):
    """收尾后惰性属性一律 fail-fast：不会悄悄重建资源。"""
    sess = _make(tmp_path)
    sess.tasks
    sess.close()
    for name in ("security", "tasks", "uri_registry", "plugin_view",
                 "sources", "formats", "library"):
        with pytest.raises(SessionError):
            getattr(sess, name)


def test_sources_cached_until_reload(tmp_path):
    """sources 惰性加载并缓存；reload() 后重新读文件。"""
    sess = _make(tmp_path)
    data = sess.paths.data_dir
    data.mkdir(parents=True, exist_ok=True)
    src = data / "sources.json"
    src.write_text('[{"id": "s1", "path": "A/"}]', encoding="utf-8")
    with session_scope(sess):
        assert [s.id for s in sess.sources.sources()] == ["s1"]
        src.write_text('[{"id": "s1", "path": "A/"}, '
                       '{"id": "s2", "path": "B/"}]', encoding="utf-8")
        assert [s.id for s in sess.sources.sources()] == ["s1"]       # 命中缓存
        sess.reload()
        assert [s.id for s in sess.sources.sources()] == ["s1", "s2"]


def test_formats_error_cached_until_reload(tmp_path):
    """坏配置的 error 也被缓存；reload() 后恢复。"""
    sess = _make(tmp_path)
    data = sess.paths.data_dir
    data.mkdir(parents=True, exist_ok=True)
    target = data / "exports.json"
    target.write_text("{", encoding="utf-8")
    with session_scope(sess):
        assert sess.formats.error() is not None
        assert sess.formats.formats() == []
        target.write_text('[{"id": "txt"}]', encoding="utf-8")
        assert sess.formats.error() is not None                # 仍命中缓存
        sess.reload()
        assert sess.formats.error() is None
        fmt = sess.formats.find("txt")
        assert fmt is not None and fmt["id"] == "builtin:txt"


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


def test_root_token_released_on_close(tmp_path):
    """ROOT 由 Session 持有，收尾时丢弃引用（不清 SecurityManager 的 digest）。"""
    sess = _make(tmp_path)
    marker = cast("TokenLike", object())
    sess.set_root_token(marker)
    assert sess._root_token is marker
    sess.close()
    assert sess._root_token is None


def test_disabled_component_raises_and_maybe_is_none(tmp_path):
    """``enable_if`` 为假：直接访问报错，``maybe`` 给 ``None``。"""
    root = tmp_path / "noplugin"
    root.mkdir(parents=True, exist_ok=True)
    sess = make_session(root, {"plugin.enabled": "false"})
    try:
        with pytest.raises(SessionError):
            sess.plugin_registry
        assert sess.maybe("plugin_registry") is None
        # 依赖插件贡献的组件仍可构建：插件关闭 = 贡献为空，不是硬依赖
        assert sess.modules.plugins is None
        assert sess.sources.tags() is not None
    finally:
        sess.close()


def test_maybe_returns_live_component(tmp_path):
    """启用的组件经 ``maybe`` 拿到的是同一份对象（不复制、不重建）。"""
    sess = _make(tmp_path)
    try:
        assert sess.maybe("tasks") is sess.tasks
        assert sess.maybe("security") is sess.security
    finally:
        sess.close()


def test_resources_build_once_and_cache(tmp_path):
    """资源表：bootstrap 组件构造期建好，其余首次访问才建并缓存。"""
    sess = _make(tmp_path)
    assert set(sess._resources) == {"config"}
    mgr = sess.tasks
    assert sess.tasks is mgr
    # tasks 的根目录来自 paths，因此装配任务表会连带建出 paths
    assert set(sess._resources) == {"config", "paths", "tasks"}
    assert "security" not in sess._resources


def test_reload_does_not_build_resources(tmp_path):
    """reload 只作用在已建资源上，不触发构建。"""
    sess = _make(tmp_path)
    sess.reload()
    assert set(sess._resources) == {"config"}
