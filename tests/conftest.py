# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""pytest 全局 fixtures。

- 把项目根加入 ``sys.path``，使 ``import lectora.*`` 可用；
- 每个测试装一个默认 Session（进程级唯一入口），测试结束统一收尾；
- 提供 ``tmp_content`` / ``vfs`` / ``ctx`` / ``config`` 等常用 fixture。
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Iterator, cast

# 引导期：`tests` 包尚不可导入，这里必须自己算根
_ROOT = Path(__file__).resolve().parent.parent
for _entry in (_ROOT / "src", _ROOT):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from tests._paths import SRC  # noqa: E402

# 包在 src/ 下，子进程（python -c / CLI 冒烟）也要能 import：sys.path 不继承，
# 得经 PYTHONPATH 传下去。
os.environ["PYTHONPATH"] = os.pathsep.join(
    p for p in (str(SRC), os.environ.get("PYTHONPATH", "")) if p)

import pytest  # noqa: E402

from lectora.components.catalog.component import (FormatsComponent,  # noqa: E402
                                              SourcesComponent)
from lectora.components.config import AppConfig  # noqa: E402
from lectora.components.config.component import ConfigComponent  # noqa: E402
from lectora.components.contribution.component import ContributionsComponent  # noqa: E402
from lectora.components.content.component import LibraryComponent  # noqa: E402
from lectora.components.content.vfs import VFS  # noqa: E402
from lectora.components.module.context import ModuleContext  # noqa: E402
from lectora.components.module.policy import RetryPolicy  # noqa: E402
from lectora.components.paths.component import PathsComponent  # noqa: E402
from lectora.components.plugin.component import PluginRegistryComponent  # noqa: E402
from lectora.components.plugin.component import PluginViewComponent  # noqa: E402
from lectora.components.security.component import (  # noqa: E402,PLC2701
    _ROOT_TOKEN_ATTR, SecurityComponent)
from lectora.core.session import (Session, install_session,  # noqa: E402
                              reset_session)
from lectora.utils.console import NullSink  # noqa: E402
from lectora.utils.http import default_http  # noqa: E402
from tests.support import make_config, make_registry, make_session  # noqa: E402

if TYPE_CHECKING:  # 仅类型：这些模块在运行期懒 import（避免循环）
    from lectora.components.content.library import Library
    from lectora.components.security import TokenLike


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
        registry=make_registry(),
        progress=NullSink(),
        retry=RetryPolicy(max_times=1, delay=0.0),
        log=logging.getLogger("test.module"),
        params={},
        work_dir="",
        access_token=default_token,
    )


@pytest.fixture(autouse=True)
def session(tmp_path: Path) -> Iterator[Session]:
    """每个测试一个默认 Session（不配日志，避免污染捕获）。"""
    sess = make_session(tmp_path)
    install_session(sess)
    try:
        yield sess
    finally:
        sess.close()
        reset_session()


@pytest.fixture
def patch_env(session: Session):
    """修补**当前 Session** 的资源（替换 library / config / 插件注册表）。

    ``patch_env(lib=..., config=...)``；要求之前已装好环境（``app_env``）。
    """
    #: 换了配置就得重建的配置派生资源（否则读到的是旧目录 / 旧插件表）
    config_bound = (SourcesComponent, FormatsComponent, PluginViewComponent,
                    PluginRegistryComponent, LibraryComponent, PathsComponent)

    def patch(**fields: Any) -> Session:
        if "config" in fields:
            session._resources[ConfigComponent] = fields.pop("config")
            for cls in config_bound:
                session._resources.pop(cls, None)
                session._components.pop(cls, None)
        if "registry" in fields:
            session._resources[PluginRegistryComponent] = fields.pop("registry")
        if "contributions" in fields:
            session._resources[ContributionsComponent] = fields.pop("contributions")
        if "lib" in fields:
            session._resources[LibraryComponent] = fields.pop("lib")
        if fields:
            raise TypeError(f"patch_env 不支持的字段：{sorted(fields)}")
        return session

    return patch


@pytest.fixture
def root_token(session: Session):
    """ROOT：装配 ``security`` 时取走，测试从 Session 私有入口读。"""
    session.get[SecurityComponent]()
    token = getattr(session, _ROOT_TOKEN_ATTR)
    assert token is not None
    return token


@pytest.fixture
def make_token(root_token, session: Session):
    """工厂 fixture：由 ROOT 派生一个 token。

    ``make_token(permissions, kind=..., name=...)`` → ``Token``。
    """

    def make(permissions, **kw):
        return session.get[SecurityComponent]().derive(root_token, permissions,
                                                       **kw)

    return make


@pytest.fixture
def default_token(make_token) -> "TokenLike":
    """fail-closed 时代裸 resolve 的默认 token（由 ROOT 派生，只读）。"""
    from lectora.components.security import DEFAULT_PERMISSIONS
    return make_token(DEFAULT_PERMISSIONS, note="test-default")


@pytest.fixture
def cli_token(make_token):
    """测试用管理身份（与启动序列同权限集）。"""
    from lectora.components.cli.component import CLI_PERMISSIONS
    from lectora.components.security import TokenKind
    return make_token(CLI_PERMISSIONS, kind=TokenKind.RUNTIME,
                      name="cli", note="test-cli")


@pytest.fixture
def config(tmp_path: Path) -> AppConfig:
    """以 ``tmp_path`` 为根的 AppConfig（sources.json 不存在也不报错）。"""
    return make_config(tmp_path)


@pytest.fixture
def app_env(tmp_path: Path, session: Session):
    """工厂 fixture：给当前 Session 装一份运行环境。

    ``app_env(assets=..., content=...)`` → 返回 ``Session``；环境一直有效到
    测试结束（由 autouse 的 ``session`` 夹具统一收尾）。不传的目录默认落在
    ``tmp_path`` 下。
    """
    def build(*, assets=None, content=None, data=None, tasks=None,
              lib: Any = None, config: AppConfig | None = None,
              plugin_registry=None, contributions=None) -> Session:
        assets_dir = Path(assets or tmp_path / "assets")
        content_dir = Path(content or tmp_path / "content")
        data_dir = Path(data or tmp_path / "data")
        tasks_dir = Path(tasks or tmp_path / "tasks")
        for d in (assets_dir, content_dir, data_dir, tasks_dir):
            d.mkdir(parents=True, exist_ok=True)
        # library 只是环境容器：默认给带 VFS 的空壳（可用 patch_env(lib=...) 换）
        stub_lib = cast("Library", SimpleNamespace(vfs=VFS(content_dir)))
        if config is not None:
            cfg = config
        else:
            # 显式给了目录就落成配置覆盖：Session 的目录一律来自 Paths
            ov: dict[str, str] = {"data": str(data_dir)}
            if assets is not None:
                ov["assets"] = str(assets_dir)
            if content is not None:
                ov["content"] = str(content_dir)
            if tasks is not None:
                ov["tasks.dir"] = str(tasks_dir)
            cfg = make_config(tmp_path, ov)
        session._resources[ConfigComponent] = cfg
        for cls in (SourcesComponent, FormatsComponent, PluginViewComponent,
                    PathsComponent):
            session._resources.pop(cls, None)
            session._components.pop(cls, None)
        session._resources[PluginRegistryComponent] = plugin_registry
        if contributions is not None:
            session._resources[ContributionsComponent] = contributions
            session._components.pop(ContributionsComponent, None)
        session._resources[LibraryComponent] = lib or stub_lib
        return session

    return build
