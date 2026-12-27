# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""Session：进程级唯一入口的作用域、显式注册、惰性加载与收尾。

- ``Session.current()`` 未安装 → ``SessionError``（不给隐式默认）；
- ``session_scope`` 退出后恢复上一层（嵌套安全）；
- ``global_fallback`` 决定请求线程能否看到（HTTP server 需要，普通作用域不要）；
- 组件显式注册（``register``），首次获取（``get`` / ``get_component``）才构造；
- 依赖由 ``@marks.dependencies`` 在注册时自动拉起；
- ``close()`` 逆序执行且幂等。
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, TypedDict

import pytest

from lectora.components.catalog.component import (FormatsComponent,
                                              SourcesComponent)
from lectora.components.cli.component import CliComponent
from lectora.components.config.component import ConfigComponent
from lectora.components.content.component import LibraryComponent
from lectora.components.module.component import ModulesComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.pipeline.component import PipelineComponent
from lectora.components.plugin.component import PluginRegistryComponent
from lectora.components.plugin.component import PluginViewComponent
from lectora.components.resource.component import UriRegistryComponent
from lectora.components.security.component import (SecurityComponent,
                                         _ROOT_TOKEN_ATTR)  # noqa: PLC2701
from lectora.components.task.component import TaskComponent
from lectora.core.session import (Component, Session, SessionError,
                                  install_session, marks, reset_session,
                                  session_scope)
from tests.support import make_boot, make_session


def _make(tmp_path: Path, name: str = "c1") -> Session:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    return make_session(root)


@marks.component("echo")
class EchoComponent(Component[str]):
    class Params(TypedDict, total=False):
        msg: str

    def __init__(self, session: "Session", params: EchoComponent.Params,
                 *, token: object = None) -> None:
        self.value: str = f"echo:{params.get('msg', '')}"

    def cleanup(self) -> None:
        self.session_cleanup_seen = True


@marks.component("count")
class CountComponent(Component[int]):
    def __init__(self, session: "Session", params: dict[str, Any],
                 *, token: object = None) -> None:
        self.value: int = 1


@marks.dependencies(EchoComponent, CountComponent)
@marks.component("rootful")
class RootfulComponent(Component[str]):
    def __init__(self, session: "Session", params: dict[str, Any],
                 *, token: object = None) -> None:
        self.value: str = "root"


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
    assert sess.get[PathsComponent]().assets_dir \
        == sess.get[ConfigComponent]().snapshot.assets
    assert sess.get[PathsComponent]().tasks_dir \
        == sess.get[ConfigComponent]().snapshot.tasks.dir
    assert sess.get[PathsComponent]().lock_dir \
        == sess.get[PathsComponent]().data_dir / "lock"
    assert LibraryComponent not in sess._resources   # 目录访问不建 VFS


def test_library_built_on_first_access(tmp_path):
    sess = _make(tmp_path)
    assert LibraryComponent not in sess._resources
    lib = sess.get[LibraryComponent]()
    assert lib is sess.get[LibraryComponent]()                    # 只建一次
    assert lib.vfs is sess.get[LibraryComponent]().vfs


def test_close_is_idempotent_and_clears(tmp_path):
    sess = _make(tmp_path)
    sess.get[LibraryComponent]()
    calls: list[str] = []
    sess.add_cleanup("a", lambda: calls.append("a"))
    sess.add_cleanup("b", lambda: calls.append("b"))
    sess.close()
    sess.close()
    assert calls == ["b", "a"]                    # LIFO
    assert sess._resources == {}


def test_close_stops_sweeper_thread(tmp_path):
    """任务清理线程是「只启动、无停止」的老缺陷：close 必须把它停掉。"""
    sess = _make(tmp_path)
    sess.get[TaskComponent]().start_sweeper()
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

    sess.add_cleanup("boom", boom)
    sess.add_cleanup("ok", lambda: calls.append("ok"))
    sess.close()
    assert calls == ["ok"]


def test_teardown_sees_live_resources(tmp_path):
    """收尾期间资源仍可读：提前置空会让 teardown 在半关闭的 Session 上重建。"""
    sess = _make(tmp_path)
    lib = sess.get[LibraryComponent]()
    seen: dict = {}
    sess.add_cleanup("peek", lambda: seen.update(
        lib=sess.get[LibraryComponent](), sec=sess.get[SecurityComponent]()))
    sess.close()
    assert seen["lib"] is lib
    assert seen["sec"] is not None


def test_lazy_attrs_do_not_resurrect_after_close(tmp_path):
    """收尾后惰性获取一律 fail-fast：不会悄悄重建资源。"""
    sess = _make(tmp_path)
    sess.get[TaskComponent]()
    sess.close()
    for cls in (SecurityComponent, TaskComponent, UriRegistryComponent,
                PluginViewComponent, SourcesComponent, FormatsComponent,
                LibraryComponent):
        with pytest.raises(SessionError):
            sess.get(cls)


def test_sources_cached_until_reload(tmp_path):
    """sources 惰性加载并缓存；reload() 后重新读文件。"""
    sess = _make(tmp_path)
    data = sess.get[PathsComponent]().data_dir
    data.mkdir(parents=True, exist_ok=True)
    src = data / "sources.json"
    src.write_text('[{"id": "s1", "path": "A/"}]', encoding="utf-8")
    with session_scope(sess):
        assert [s.id for s in sess.get[SourcesComponent]().sources()] == ["s1"]
        src.write_text('[{"id": "s1", "path": "A/"}, '
                       '{"id": "s2", "path": "B/"}]', encoding="utf-8")
        assert [s.id for s in sess.get[SourcesComponent]().sources()] == ["s1"]
        sess.reload()
        assert [s.id for s in sess.get[SourcesComponent]().sources()] \
            == ["s1", "s2"]


def test_formats_error_cached_until_reload(tmp_path):
    """坏配置的 error 也被缓存；reload() 后恢复。"""
    sess = _make(tmp_path)
    data = sess.get[PathsComponent]().data_dir
    data.mkdir(parents=True, exist_ok=True)
    target = data / "exports.json"
    target.write_text("{", encoding="utf-8")
    with session_scope(sess):
        assert sess.get[FormatsComponent]().error() is not None
        assert sess.get[FormatsComponent]().formats() == []
        target.write_text('[{"id": "txt"}]', encoding="utf-8")
        assert sess.get[FormatsComponent]().error() is not None  # 仍命中缓存
        sess.reload()
        assert sess.get[FormatsComponent]().error() is None
        fmt = sess.get[FormatsComponent]().find("txt")
        assert fmt is not None and fmt["id"] == "lectora:txt"


def test_tasks_close_waits_then_rejects(tmp_path):
    """停机：等在跑任务结束；之后 create 一律拒绝。"""
    sess = _make(tmp_path)
    mgr = sess.get[TaskComponent]()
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
    sess.get[SecurityComponent]()       # 装配时取走 ROOT 并交给 Session
    assert getattr(sess, _ROOT_TOKEN_ATTR, None) is not None
    sess.close()
    assert not hasattr(sess, _ROOT_TOKEN_ATTR)


def test_disabled_component_raises_and_maybe_is_none(tmp_path):
    """``enable_if`` 为假：直接获取报错，``maybe`` 给 ``None``。"""
    root = tmp_path / "noplugin"
    root.mkdir(parents=True, exist_ok=True)
    sess = make_session(root, {"plugin.enabled": "false"})
    try:
        with pytest.raises(SessionError):
            sess.get[PluginRegistryComponent]()
        assert sess.maybe[PluginRegistryComponent]() is None
        assert sess.maybe(PluginRegistryComponent) == (None,)
        # 插件关闭时内核组件仍可用：内置模块可解析，数据源视图可构建
        modules = sess.get[ModulesComponent]()
        assert modules.get("update-library").manifest.id == "update-library"
        assert sess.get[SourcesComponent]().tags() is not None
    finally:
        sess.close()


def test_maybe_returns_live_component(tmp_path):
    """启用的组件经 ``maybe`` 拿到的是同一份对象（不复制、不重建）。"""
    sess = _make(tmp_path)
    try:
        assert sess.maybe[TaskComponent]() is sess.get[TaskComponent]()
        assert sess.maybe[SecurityComponent]() is sess.get[SecurityComponent]()
    finally:
        sess.close()


def test_resources_build_once_and_cache(tmp_path):
    """资源表：bootstrap 组件注册即建好，其余首次获取才建并缓存。"""
    sess = _make(tmp_path)
    assert set(sess._resources) == {ConfigComponent}
    mgr = sess.get[TaskComponent]()
    assert sess.get[TaskComponent]() is mgr
    # tasks 的根目录来自 paths，因此装配任务表会连带建出 paths
    assert set(sess._resources) == {
        ConfigComponent, PathsComponent, TaskComponent}
    assert SecurityComponent not in sess._resources


def test_reload_does_not_build_resources(tmp_path):
    """reload 只作用在已建资源上，不触发构建。"""
    sess = _make(tmp_path)
    sess.reload()
    assert set(sess._resources) == {ConfigComponent}


def test_explicit_register_and_access_forms(tmp_path):
    """register/get/get_component/maybe/maybe_component 的调用式与下标式。"""
    boot = make_boot(tmp_path)
    sess = Session(boot)
    try:
        assert sess._registry == {}
        assert sess.register(EchoComponent) == (True,)
        assert sess.register[EchoComponent]() is False
        assert sess.register(CountComponent) == (True,)

        assert sess.get[EchoComponent]() == "echo:"
        assert sess.get(EchoComponent) == ("echo:",)
        assert sess.get(EchoComponent, CountComponent) == ("echo:", 1)
        assert isinstance(sess.get_component[EchoComponent](),
                          EchoComponent)
        assert len(sess.get_component(EchoComponent, CountComponent)) == 2
        assert sess.maybe[EchoComponent]() == "echo:"
        assert sess.maybe(EchoComponent, CountComponent) == ("echo:", 1)
        assert sess.maybe_component[EchoComponent]() \
            is sess.get_component[EchoComponent]()
        assert len(sess.maybe_component(EchoComponent)) == 1
    finally:
        sess.close()


def test_register_with_component_params(tmp_path):
    """下标注册形式可携带组件自己的 Params，重复注册不覆盖。"""
    sess = Session(make_boot(tmp_path))
    try:
        assert sess.register[EchoComponent](
            EchoComponent.Params(msg="hi")) is True
        assert sess.get[EchoComponent]() == "echo:hi"
        assert sess.register[EchoComponent](
            EchoComponent.Params(msg="other")) is False
        assert sess.get[EchoComponent]() == "echo:hi"
    finally:
        sess.close()


def test_register_pulls_dependencies(tmp_path):
    """``@marks.dependencies`` 在注册时自动拉起依赖。"""
    boot = make_boot(tmp_path)
    sess = Session(boot)
    try:
        assert sess.register[RootfulComponent]() is True
        assert sess.register[EchoComponent]() is False
        assert sess.register[CountComponent]() is False
        assert sess.get[RootfulComponent]() == "root"
        assert sess.get(EchoComponent, CountComponent) == ("echo:", 1)
    finally:
        sess.close()


def test_import_does_not_register_components(tmp_path):
    """只导入组件模块不产生注册：新 Session 注册表为空。"""
    import lectora.components.content.library  # noqa: F401
    import lectora.components.config.component  # noqa: F401
    sess = Session(make_boot(tmp_path))
    try:
        assert sess._registry == {}
        with pytest.raises(SessionError):
            sess.get[LibraryComponent]()
    finally:
        sess.close()


def test_unregistered_and_missing_errors(tmp_path):
    boot = make_boot(tmp_path)
    sess = Session(boot)
    try:
        with pytest.raises(SessionError):
            sess.get[EchoComponent]()
        assert sess.maybe[EchoComponent]() is None
        assert sess.maybe_component[EchoComponent]() is None
        with pytest.raises(TypeError):
            sess.register(int)  # type: ignore[arg-type]
        with pytest.raises(SessionError):
            sess.get[CliComponent]()
    finally:
        sess.close()
