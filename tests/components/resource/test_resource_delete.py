# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``delete://assets/<...>`` 运行器：包含性兜底 + 目录 recursive 开关。

删除不可逆，因此这里守三件事：

- **落点在 assets 内**（origin 已校验一次，运行器再校验一次 —— 纵深防御）；
- **目录要显式 recursive**：默认拒绝对目录动手；
- **权限显式**：``delete://`` 不在任何默认权限集里，没声明就 401。
"""
from __future__ import annotations

from pathlib import Path

from lectora.components.resource.runners import DeleteRunner
from lectora.core.session import Session
from lectora.components.paths.component import PathsComponent
from lectora.components.security.component import SecurityComponent
from lectora.components.resource.component import UriRegistryComponent


def _runner() -> DeleteRunner:
    return DeleteRunner()


# --------------------------------------------------------------------------- #
# 参数 / 环境
# --------------------------------------------------------------------------- #

class TestRunnerGuards:
    def test_non_path_content(self, app_env):
        app_env()
        resp = _runner().run("assets/cache/a.png", {})
        assert not resp.ok
        assert resp.data["code"] == "malformed"

    def test_no_app_context(self):
        """环境缺失 → internal（不是把相对路径当目标乱删）。"""
        from lectora.core.session import reset_session
        reset_session()
        resp = _runner().run(Path("a.png"), {})
        assert not resp.ok
        assert resp.data["code"] == "internal"

    def test_outside_assets_rejected(self, app_env, tmp_path):
        """纵深防御：绕过 origin 直接给 assets 外的路径也必须被拒。"""
        app_env()
        outside = tmp_path / "outside.txt"
        outside.write_text("x", encoding="utf-8")
        resp = _runner().run(outside, {})
        assert not resp.ok
        assert resp.data["code"] == "malformed"
        assert "越界" in resp.data["message"] or "之外" in resp.data["message"]
        assert outside.exists()

    def test_missing_file(self, app_env):
        env = app_env()
        resp = _runner().run(env.get[PathsComponent]().assets_dir / "cache" / "nope.png", {})
        assert not resp.ok
        assert resp.data["code"] == "not_found"


# --------------------------------------------------------------------------- #
# 文件 / 目录
# --------------------------------------------------------------------------- #

class TestDelete:
    def test_file(self, app_env):
        env = app_env()
        target = env.get[PathsComponent]().assets_dir / "cache" / "a.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
        resp = _runner().run(target, {})
        assert resp.ok
        assert resp.data == {"removed": 1, "recursive": False}
        assert not target.exists()

    def test_directory_requires_recursive(self, app_env):
        """手滑写错一层就删掉整个 assets —— 默认必须拒绝目录。"""
        env = app_env()
        d = env.get[PathsComponent]().assets_dir / "cache" / "sub"
        d.mkdir(parents=True, exist_ok=True)
        resp = _runner().run(d, {})
        assert not resp.ok
        assert resp.data["code"] == "malformed"
        assert "recursive" in resp.data["message"]
        assert d.is_dir()

    def test_directory_recursive(self, app_env):
        env = app_env()
        d = env.get[PathsComponent]().assets_dir / "cache" / "sub"
        (d / "deep").mkdir(parents=True, exist_ok=True)
        (d / "a.txt").write_bytes(b"x")
        (d / "deep" / "b.txt").write_bytes(b"x")
        resp = _runner().run(d, {"recursive": "1"})
        assert resp.ok
        assert resp.data == {"removed": 3, "recursive": True}
        assert not d.exists()

    def test_empty_directory_recursive(self, app_env):
        env = app_env()
        d = env.get[PathsComponent]().assets_dir / "cache" / "empty"
        d.mkdir(parents=True, exist_ok=True)
        resp = _runner().run(d, {"recursive": "true"})
        assert resp.ok
        assert resp.data["removed"] == 0
        assert not d.exists()

    def test_recursive_flag_accepts_truthy_forms(self, app_env):
        for raw in ("1", "true", "yes", "on", "TRUE"):
            env = app_env()
            d = env.get[PathsComponent]().assets_dir / f"cache/{raw.lower()}"
            d.mkdir(parents=True, exist_ok=True)
            assert _runner().run(d, {"recursive": raw}).ok, raw


# --------------------------------------------------------------------------- #
# 经注册表（鉴权 + origin 联动）
# --------------------------------------------------------------------------- #

class TestThroughRegistry:
    def test_registered(self):
        assert Session.current().get[UriRegistryComponent]().has("delete", "assets") is True

    def test_end_to_end_file(self, app_env, root_token):
        env = app_env()
        target = env.get[PathsComponent]().assets_dir / "cache" / "a.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
        resp = Session.current().get[UriRegistryComponent]().resolve("delete://assets/cache/a.png",
                                              token=root_token)
        assert resp.ok
        assert resp.data == {"removed": 1, "recursive": False}
        assert not target.exists()

    def test_end_to_end_recursive_cache_dir(self, app_env, root_token):
        """脚本清中转缓存的真实形态：``modules/<ns>:<name>/cache/<id>``。"""
        env = app_env()
        d = (env.get[PathsComponent]().assets_dir / "local" / "modules" / "sudugu"
             / "get-txt" / "cache" / "51")
        (d / "sub").mkdir(parents=True)
        (d / "part-1.txt").write_bytes(b"x")
        (d / "sub" / "part-2.txt").write_bytes(b"x")
        uri = "delete://assets/modules/sudugu:get-txt/cache/51"
        reg = Session.current().get[UriRegistryComponent]()

        resp = reg.resolve(uri, token=root_token)          # 缺 recursive
        assert not resp.ok
        assert resp.data["code"] == "malformed"
        assert d.is_dir()

        resp = reg.resolve(uri + "?recursive=1", token=root_token)
        assert resp.ok
        assert resp.data["removed"] == 3
        assert not d.exists()

    def test_end_to_end_missing_is_not_found(self, app_env, root_token):
        app_env()
        resp = Session.current().get[UriRegistryComponent]().resolve(
            "delete://assets/cache/nope.png", token=root_token)
        assert not resp.ok
        assert resp.data["code"] == "not_found"

    def test_requires_explicit_permission(self, app_env, root_token):
        """``delete://`` 不在默认权限集里：只给读权限的 token 删不掉东西。"""
        env = app_env()
        target = env.get[PathsComponent]().assets_dir / "cache" / "a.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
        limited = Session.current().get[SecurityComponent]().derive(
            root_token, ["get://assets/**"], name="limited")
        resp = Session.current().get[UriRegistryComponent]().resolve("delete://assets/cache/a.png",
                                              token=limited)
        assert not resp.ok
        assert resp.data["code"] == "unauthorized"
        assert target.exists()                  # 一个字节都没动

    def test_without_token_is_rejected(self, app_env):
        env = app_env()
        target = env.get[PathsComponent]().assets_dir / "cache" / "a.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
        resp = Session.current().get[UriRegistryComponent]().resolve("delete://assets/cache/a.png")
        assert not resp.ok
        assert resp.data["code"] == "unauthenticated"
        assert target.exists()
