# -*- coding: utf-8 -*-
"""装配 Library：注入 placeholder 执行器，并注入进程级 AppContext。

``load_lib`` 是 CLI 各命令唯一的 Library 出口，因此这里也是 **AppContext
的注入点**（core 层环境一次性装好，之后 origin / runner 经
``AppContext.current()`` 取环境）。AppContext 只装环境与启动级 ROOT token；
请求级身份（token）沿调用链显式传递。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ..content.library import Library
from ..core.app_context import AppContext, install_app_context
from ..core.config import AppConfig
from ..core.console import get_logger
from ..module.registry import get_module
from ..pipeline import load_pipeline_file, run_subpipeline
from ..security import (DEFAULT_TOKEN_PREFIX, TokenKind, TokenLike,
                        get_default_security)
from ..tasks import get_task_manager

# CLI 进程（应用自身）的权限：读内容 / 读资源 / 展开 base / 查配置 / 视图。
# 写路径（open:// json://）不在这里发：更新源与占位符流水线各自按最小权限
# 从 ROOT 派生自己的 token（见 pipeline/source.py 与 derive_pipeline_token）。
_APP_PERMISSIONS = (
    "get://assets/**",
    "get://content/**",
    "url-bases://assets/**",
    "library://content/**",
    "get://config/**",
)

_app_token: Optional[TokenLike] = None


def app_runtime_token() -> TokenLike:
    """CLI 进程的**应用身份**：由 ``AppContext.root_token`` 派生一次 runtime token。

    身份沿调用链显式传递（``Library.get_md`` / ``export`` —— 谁调用就用谁的）。
    同一个 SecurityManager 下只派生一次，之后复用；SecurityManager
    被重置（测试）后缓存随之失效，重新派生。
    """
    global _app_token
    sec = get_default_security()
    if _app_token is not None and sec.lookup(_app_token) is not None:
        return _app_token
    root = AppContext.current().root_token
    if root is None:
        raise RuntimeError("AppContext 未携带 ROOT token（load_lib 未执行？）")
    _app_token = sec.derive(root, _APP_PERMISSIONS, kind=TokenKind.RUNTIME,
                            prefix=DEFAULT_TOKEN_PREFIX, note="cli")
    return _app_token


_legacy_warned = False


def load_lib(config: AppConfig, plugin_registry: Any = None) -> Library:
    """装配 Library 与 AppContext；``plugin_registry`` 由 CLI 层显式传入。"""

    global _legacy_warned
    if not _legacy_warned:
        _legacy_warned = True
        legacy = Path(config.project_root) / "exports"
        if legacy.is_dir():
            get_logger("cli").info(
                "检测到旧导出目录 %s；已改用 %s，可手动删除旧目录",
                legacy, Path(config.snapshot.tasks.dir) / "product")

    def _placeholder_runner(chapter, work_dir: str) -> None:
        log = get_logger("placeholder")
        env = AppContext.current()
        task = get_task_manager().create(
            "placeholder", work_dir, title=f"加载 {work_dir}",
            token=env.root_token, render=True)

        def _run(t) -> None:
            pf = load_pipeline_file(chapter, env.data_dir)
            log.debug("占位符加载 rel=%s pipeline=%s token=%s",
                      work_dir, pf.steps, bool(pf.token))
            run_subpipeline(
                pf.steps, work_dir, env.vfs,
                sink=t.sink,
                lock_dir=env.lock_dir,
                registry=env.plugin_registry,
                token=pf.token,
                cancel=t.check_cancel,
            )

        mgr = get_task_manager()
        mgr.submit(task, _run)
        # VFS.read 是同步契约：提交后必须等到结束再返回章节
        snap = task.wait()
        if snap.get("state") != "done":
            err = snap.get("error") or snap.get("state")
            log.error("占位符加载失败 rel=%s: %s", work_dir, err)
            raise RuntimeError(err)
        log.debug("占位符加载完成 rel=%s", work_dir)

    lib = Library(config,
                  plugin_resolver=get_module,
                  placeholder_runner=_placeholder_runner)
    install_app_context(AppContext.from_config(
        config, lib, plugin_registry=plugin_registry))
    return lib


__all__ = ["load_lib", "app_runtime_token"]
