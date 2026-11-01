# -*- coding: utf-8 -*-
"""Session 资源表：属性名、注解、init / reload / close 的唯一真值。

加一个运行期资源 = 在 :data:`RESOURCES` 里加一项：Session 导入期把每项装成
惰性属性（首次访问才 init、init 成功即登记收尾），类型侧由生成物
``_session_resources.pyi`` 提供（``tools/gen_session_stub.py``）。属性清单与
类型清单各写一份必然漂移 —— 表在，pyi 就只能是生成出来的那一份。

:data:`RESOURCES` 的**顺序即声明顺序**，与收尾顺序无关（收尾仍按实际创建
顺序逆序，见 ``Session.register``）。
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Callable, Optional

if TYPE_CHECKING:  # 仅类型：运行期不在 core 层导入 Session 自身
    from .session import Session


@dataclass(frozen=True, slots=True)
class ResourceSpec:
    """一个运行期资源的声明。

    ``py_type`` 是生成 pyi 用的注解文本（与 :data:`STUB_IMPORTS` 对应）；
    ``reload`` / ``close`` 只在非空时参与 ``Session.reload()`` / 收尾。
    """

    name: str
    py_type: str
    init: Callable[["Session"], Any]
    reload: Optional[Callable[[Any], None]] = None
    close: Optional[Callable[[Any], None]] = None


# --------------------------------------------------------------------------- #
# init：一律在函数内 import，避免 core → 上层的模块级循环
# --------------------------------------------------------------------------- #

def _security(sess: "Session") -> Any:
    from ..security import SecurityManager

    return SecurityManager(persist_path=sess.paths.token_store)


def _uri_registry(sess: "Session") -> Any:
    from ..resource.runners import register_builtin_runners
    from ..resource.uri import UriRegistry

    registry = UriRegistry()
    register_builtin_runners(registry)
    return registry


def _plugin_view(sess: "Session") -> Any:
    from ..plugin.view import PluginView

    return PluginView.from_config(sess.config)


def _plugin_registry(sess: "Session") -> Any:
    """插件代码的加载结果；``plugin.enabled=false`` 时给 ``None``。"""
    if not sess.config.snapshot.plugin.enabled:
        return None
    from ..plugin import load_plugins

    return load_plugins(sess.plugin_view)


def _catalog(sess: "Session") -> Any:
    from .catalog import Catalog

    return Catalog(sess.config, sess.plugin_registry)


def _modules(sess: "Session") -> Any:
    from ..module.registry import ModuleRegistry

    return ModuleRegistry(sess.plugin_registry)


def _tasks(sess: "Session") -> Any:
    from ..task import (TaskManager, default_task_policy,
                        task_policy_from_config)

    policy = task_policy_from_config(sess.config) or default_task_policy()
    return TaskManager(policy=policy)


def _library(sess: "Session") -> Any:
    """内容库（含 VFS / AssetStore / 占位符执行器）。"""
    from functools import partial

    from ..content.library import Library
    from ..pipeline.placeholder import run_placeholder

    token = sess._take_library_token()
    lib = Library(
        sess.config,
        placeholder_factory=lambda vfs: partial(
            run_placeholder, vfs=vfs, tasks=sess.tasks,
            data_dir=sess.paths.data_dir, lock_dir=sess.paths.lock_dir,
            modules=sess.modules, token=token),
        uri_registry=sess.uri_registry,
    )
    _warn_legacy_exports(sess)
    return lib


def _warn_legacy_exports(sess: "Session") -> None:
    """旧导出目录提醒（每个 Session 只报一次）。"""
    if sess._legacy_warned:
        return
    sess._legacy_warned = True
    legacy = sess.paths.project_root / "exports"
    if legacy.is_dir():
        from ..core.console import get_logger

        get_logger("core.session").info(
            "检测到旧导出目录 %s；已改用 %s，可手动删除旧目录",
            legacy, sess.paths.tasks_dir / "product")


def _close_tasks(manager: Any) -> None:
    manager.close()


def _close_library(lib: Any) -> None:
    lib.close()


def _reload_plugin_view(view: Any) -> None:
    view.reload()


def _reload_catalog(catalog: Any) -> None:
    catalog.reload()


RESOURCES: tuple[ResourceSpec, ...] = (
    ResourceSpec("security", "SecurityManager", _security),
    ResourceSpec("uri_registry", "UriRegistry", _uri_registry),
    ResourceSpec("plugin_view", "PluginView", _plugin_view,
                 reload=_reload_plugin_view),
    ResourceSpec("plugin_registry", "PluginRegistry | None", _plugin_registry),
    ResourceSpec("modules", "ModuleRegistry", _modules),
    ResourceSpec("catalog", "Catalog", _catalog, reload=_reload_catalog),
    ResourceSpec("tasks", "TaskManager", _tasks, close=_close_tasks),
    ResourceSpec("library", "Library", _library, close=_close_library),
)

#: 生成 pyi 时的 import 行（注解文本里出现的类型必须在这里可解析）。
STUB_IMPORTS: tuple[str, ...] = (
    "from ..content.library import Library",
    "from ..module.registry import ModuleRegistry",
    "from ..plugin.registry import PluginRegistry",
    "from ..plugin.view import PluginView",
    "from ..resource.uri import UriRegistry",
    "from ..security import SecurityManager",
    "from ..task import TaskManager",
    "from .catalog import Catalog",
)

RESOURCE_BY_NAME: dict[str, ResourceSpec] = {
    spec.name: spec for spec in RESOURCES}


# --------------------------------------------------------------------------- #
# 安装 / 查找
# --------------------------------------------------------------------------- #

def install(cls: type) -> None:
    """把 :data:`RESOURCES` 安装为 ``cls`` 的惰性属性。"""
    for spec in RESOURCES:
        setattr(cls, spec.name, property(partial(_lookup, spec)))


def _lookup(spec: ResourceSpec, sess: "Session") -> Any:
    """首次访问建资源并登记收尾；收尾期间仍返回已建对象。"""
    sess._ensure_open()
    with sess._lock:
        built = sess._resources
        if spec.name in built:
            return built[spec.name]
        obj = spec.init(sess)
        built[spec.name] = obj
        if spec.close is not None:
            sess.register(spec.name, partial(spec.close, obj))
        return obj


def reload_all(sess: "Session") -> None:
    """对**已建**资源执行各自的 reload（未建的不触发构建）。"""
    for spec in RESOURCES:
        if spec.reload is None:
            continue
        obj = sess._resources.get(spec.name)
        if obj is not None:
            spec.reload(obj)


__all__ = ["RESOURCES", "RESOURCE_BY_NAME", "STUB_IMPORTS", "ResourceSpec",
           "install", "reload_all"]
