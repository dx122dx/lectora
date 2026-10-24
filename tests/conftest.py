# -*- coding: utf-8 -*-
"""pytest 全局 fixtures。

- 把项目根加入 ``sys.path``，使 ``import src.*`` 可用；
- 提供 ``tmp_content`` / ``vfs`` / ``ctx`` / ``config`` 等常用 fixture。
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

# 让 `import src.*` 可用（pytest 不一定自动加 rootdir）
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pytest  # noqa: E402

from src.content.vfs import VFS  # noqa: E402
from src.core.config import AppConfig  # noqa: E402
from src.core.console import NullSink  # noqa: E402
from src.core.http import default_http  # noqa: E402
from src.core.retry import RetryPolicy  # noqa: E402
from src.module.context import ModuleContext  # noqa: E402

if TYPE_CHECKING:  # 仅类型：这些模块在运行期懒 import（避免循环）
    from src.content.library import Library
    from src.security import TokenLike


@pytest.fixture
def tmp_content(tmp_path: Path) -> Path:
    """临时 content/ 目录。"""
    p = tmp_path / "content"
    p.mkdir(parents=True, exist_ok=True)
    return p


@pytest.fixture
def vfs(tmp_content: Path) -> VFS:
    """绑定到 ``tmp_content`` 的 VFS。"""
    return VFS(tmp_content)


@pytest.fixture
def ctx(vfs: VFS, default_token: "TokenLike") -> ModuleContext:
    """模块执行上下文（进度丢弃、重试 1 次、日志静默、带默认 token）。"""
    return ModuleContext(
        vfs=vfs,
        http=default_http(),
        progress=NullSink(),
        retry=RetryPolicy(max_times=1, delay=0.0),
        log=lambda _m: None,
        spec={},
        params={},
        work_dir="",
        access_token=default_token,
    )


@pytest.fixture
def patch_env():
    """修补**已安装**的 AppContext（替换 lib / config / 目录等）。

    ``patch_env(lib=..., config=...)``；要求之前已装好环境（``app_env``）。
    """
    from src.core.app_context import AppContext, install_app_context

    def patch(**fields: Any) -> AppContext:
        new = AppContext.current().replace(**fields)
        install_app_context(new)
        return new

    return patch


@pytest.fixture
def root_token():
    """取一次 ROOT（``take_root()`` 是一次性入口，测试内只调用一次）。"""
    from src.security import get_default_security
    return get_default_security().take_root()


@pytest.fixture
def make_token(root_token):
    """工厂 fixture：由 ROOT 派生一个 token。

    ``make_token(permissions, kind=..., prefix=...)`` → ``Token``。
    """
    from src.security import get_default_security

    def make(permissions, **kw):
        return get_default_security().derive(root_token, permissions, **kw)

    return make


@pytest.fixture
def default_token(make_token) -> "TokenLike":
    """fail-closed 时代裸 resolve 的默认 token（由 ROOT 派生，只读）。"""
    from src.security import DEFAULT_PERMISSIONS
    return make_token(DEFAULT_PERMISSIONS, note="test-default")


@pytest.fixture
def config(tmp_path: Path) -> AppConfig:
    """以 ``tmp_path`` 为根的 AppConfig（sources.json 不存在也不报错）。"""
    return AppConfig(root=tmp_path)

@pytest.fixture(autouse=True)
def _reset_singletons():
    """每个测试前后清空 registry / security 单例与 AppContext。"""
    from src.core.app_context import reset_app_context
    from src.resource.uri import reset_default_registry
    from src.security import reset_default_security
    from src.tasks import reset_task_manager
    reset_default_registry()
    reset_default_security()
    reset_app_context()
    reset_task_manager()
    yield
    reset_default_registry()
    reset_default_security()
    reset_app_context()
    reset_task_manager()


@pytest.fixture
def app_env(tmp_path: Path, root_token):
    """工厂 fixture：构造**并安装**一个 AppContext（core 层环境）。

    ``app_env(assets=..., content=...)`` → 返回 ``AppContext``；环境一直
    有效到测试结束（由 ``_reset_singletons`` 统一清）。不传的目录默认落在
    ``tmp_path`` 下。用 ``install_app_context``（进程级回退）而不是作用域：
    被测代码常跑在别的线程（HTTP server），线程不继承 contextvar。

    ``root_token``（本测试唯一一次 ``take_root()``）随环境注入 —— 与生产
    一致：ROOT 在环境里，其余 token 都由它派生。
    """
    from src.core.app_context import AppContext, install_app_context

    def build(*, assets=None, content=None, data=None, tasks=None,
              lib: Any = None, config=None, plugin_registry=None) -> AppContext:
        assets_dir = Path(assets or tmp_path / "assets")
        content_dir = Path(content or tmp_path / "content")
        data_dir = Path(data or tmp_path / "data")
        tasks_dir = Path(tasks or tmp_path / "tasks")
        for d in (assets_dir, content_dir, data_dir, tasks_dir):
            d.mkdir(parents=True, exist_ok=True)
        # lib 只是环境容器：默认给空壳（需要时用 patch_env(lib=...) 换）
        stub_lib = cast("Library", SimpleNamespace())
        ctx = AppContext(
            data_dir=data_dir, assets_dir=assets_dir,
            lock_dir=data_dir / "lock", tasks_dir=tasks_dir,
            vfs=VFS(content_dir), lib=lib or stub_lib,
            config=config if config is not None else AppConfig(root=tmp_path),
            # 启动级 ROOT token（所有 token 的派生源）随环境注入
            root_token=root_token,
            plugin_registry=plugin_registry,
        )
        return install_app_context(ctx)

    return build