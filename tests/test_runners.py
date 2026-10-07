# -*- coding: utf-8 -*-
"""内置 Runner 单元测试（新 URI 语义：<runner>://<origin_type>/<path>）。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.content.library import ChildrenStream, SearchStream
from src.json_file import JsonFile
from src.resource.runners import register_builtin_runners
from src.resource.uri import (AssetRef, UriFacade, UriRegistry,
                              get_default_registry, reset_default_registry)


@pytest.fixture
def reg():
    r = UriRegistry()
    register_builtin_runners(r)
    return r


# 本文件测的是「Runner 矩阵」（含写路径与非法组合），故用一个宽授权 token：
# 让 open:// / json:// / read:// 之类写路径走得通，同时用两个非法模式
# （bogus://assets/ 与 get://bogus/）确保失败发生在**分派层**而非鉴权层。
_RUNNER_PERMISSIONS = [
    "get://assets/**", "get://content/**", "get://external/**",
    "get://config/**", "get://task/**", "library://content/**",
    "read://assets/**", "open://assets/**", "json://assets/**",
    "url-bases://assets/**",
    "bogus://assets/**", "get://bogus/**",
]


@pytest.fixture
def runner_token(root_token) -> str:
    from src.security import get_default_security
    return str(get_default_security().derive(root_token, _RUNNER_PERMISSIONS,
                                             note="test-runners"))


@pytest.fixture
def ctx(tmp_path, runner_token, app_env):
    assets = tmp_path / "assets"
    content = tmp_path / "content"
    assets.mkdir()
    content.mkdir()
    # 环境（assets 根 / vfs / lib / config）由 core 层的 AppContext 提供；
    # 本夹具保留的只是「身份 + 便于写文件的目录引用」。
    app_env(assets=assets, content=content, exports=assets)
    return SimpleNamespace(
        assets_dir=assets,
        vfs=SimpleNamespace(root=content),
        source_ns="ns",
        source_name="src",
        access_token=runner_token,
    )


def _write(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, (bytes, bytearray)):
        p.write_bytes(data)
    else:
        p.write_text(json.dumps(data), encoding="utf-8")


class TestGetRunnerAsset:
    def test_get_file(self, reg, ctx):
        """文件类内容 → open 的 IO（绝对路径，可用 f.name）。"""
        _write(ctx.assets_dir / "cache" / "a.png", b"\x89PNG\r\n\x1a\n")
        r = reg.resolve("get://assets/cache/a.png", token=ctx.access_token)
        assert r.ok and r.kind == "open"
        with r.data as f:
            assert Path(f.name).is_absolute()
            assert f.read() == b"\x89PNG\r\n\x1a\n"

    def test_get_at_field(self, reg, ctx):
        _write(ctx.assets_dir / "local" / "sources" / "ns" / "src"
               / "constants.json", {"image_bases": ["http://x/"]})
        r = reg.resolve(
            "get://assets/sources/ns:src/@image_bases", token=ctx.access_token)
        assert r.ok and r.kind == "value"
        assert r.data == ["http://x/"]

    def test_get_dollar_nested(self, reg, ctx):
        _write(ctx.assets_dir / "raw.json", {"a": {"b": {"c": 42}}})
        r = reg.resolve("get://assets/raw.json$a.b.c", token=ctx.access_token)
        assert r.ok and r.data == 42

    def test_get_shared(self, reg, ctx):
        _write(ctx.assets_dir / "shared" / "foo" / "constants.json",
               {"k": "v"})
        r = reg.resolve(
            "get://assets/shared/foo/constants.json$k", token=ctx.access_token)
        assert r.ok and r.kind == "value"
        assert r.data == "v"

    def test_get_file_missing(self, reg, ctx):
        r = reg.resolve("get://assets/cache/missing.png", token=ctx.access_token)
        assert not r.ok and r.kind == "error"
        assert "文件不存在" in r.data["message"]

    def test_get_json_invalid(self, reg, ctx):
        p = ctx.assets_dir / "bad.json"
        p.write_text("{bad json", encoding="utf-8")
        r = reg.resolve("get://assets/bad.json$a", token=ctx.access_token)
        assert not r.ok
        assert "JSON 非法" in r.data["message"]

    def test_get_field_missing(self, reg, ctx):
        _write(ctx.assets_dir / "c.json", {"x": 1})
        r = reg.resolve("get://assets/c.json$nope", token=ctx.access_token)
        assert not r.ok
        assert "字段不存在" in r.data["message"]


class TestGetRunnerContent:
    def test_content(self, reg, ctx, patch_env):
        patch_env(lib=SimpleNamespace(
            get_md=lambda rel, token="": {"title": "T", "rel": rel}))
        r = reg.resolve("get://content/Halu/0001/0001", token=ctx.access_token)
        assert r.ok and r.kind == "content"
        assert r.data["rel"] == "Halu/0001/0001"

    def test_content_missing(self, reg, ctx, patch_env):
        patch_env(lib=SimpleNamespace(get_md=lambda rel, token="": None))
        r = reg.resolve("get://content/xxx", token=ctx.access_token)
        assert not r.ok
        assert "章节不存在" in r.data["message"]

    def test_content_no_lib(self, reg, ctx, patch_env):
        """env.lib 是占位对象（没有 get_md）→ internal 而不是 500 裸抛。"""
        patch_env(lib=SimpleNamespace())
        r = reg.resolve("get://content/Halu/0001", token=ctx.access_token)
        assert not r.ok
        assert r.data["code"] == "internal"


class TestGetRunnerExternal:
    def test_external(self, reg, ctx):
        r = reg.resolve(
            "get://external/http%3A%2F%2Fx%2Fy.png%3Fa%3D1", token=ctx.access_token)
        assert r.ok and r.kind == "url"
        assert r.data == "http://x/y.png?a=1"


class TestReadRunner:
    def test_read(self, reg, ctx):
        p = ctx.assets_dir / "cache" / "a.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("hello", encoding="utf-8")
        r = reg.resolve("read://assets/cache/a.txt", token=ctx.access_token)
        assert r.ok and r.kind == "open"
        try:
            assert r.data.read() == "hello"
        finally:
            r.data.close()


class TestOpenRunner:
    def test_open_wb_round_trip(self, reg, ctx):
        r = reg.resolve("open://assets/tmp/out.bin?mode=wb", token=ctx.access_token)
        assert r.ok and r.kind == "open"
        r.data.write(b"\x00\x01\x02")
        r.data.close()
        assert (ctx.assets_dir / "tmp" / "out.bin").read_bytes() \
            == b"\x00\x01\x02"

    def test_open_w_text(self, reg, ctx):
        r = reg.resolve(
            "open://assets/tmp/out.txt?mode=w&encoding=utf-8", token=ctx.access_token)
        assert r.ok
        r.data.write("你好\n")
        r.data.close()
        assert (ctx.assets_dir / "tmp" / "out.txt").read_text(
            encoding="utf-8") == "你好\n"

    def test_open_creates_parent(self, reg, ctx):
        r = reg.resolve(
            "open://assets/deep/a/b/c.txt?mode=w&encoding=utf-8", token=ctx.access_token)
        assert r.ok
        r.data.write("x")
        r.data.close()
        assert (ctx.assets_dir / "deep" / "a" / "b" / "c.txt").is_file()

    def test_open_shared(self, reg, ctx):
        r = reg.resolve(
            "open://assets/shared/foo/data.txt?mode=w&encoding=utf-8", token=ctx.access_token)
        assert r.ok
        r.data.write("x")
        r.data.close()
        assert (ctx.assets_dir / "shared" / "foo" / "data.txt").is_file()


class TestJsonRunner:
    def test_json_returns_jsonfile(self, reg, ctx):
        _write(ctx.assets_dir / "c.json", {"a": {"b": 42}})
        r = reg.resolve("json://assets/c.json", token=ctx.access_token)
        assert r.ok and r.kind == "json"
        assert isinstance(r.data, JsonFile)
        assert r.data["a.b"] == 42

    def test_json_missing_file_empty(self, reg, ctx):
        r = reg.resolve("json://assets/no/such.json", token=ctx.access_token)
        assert r.ok
        assert isinstance(r.data, JsonFile)
        assert r.data.data == {}

    def test_json_flush_round_trip(self, reg, ctx):
        r = reg.resolve("json://assets/c.json", token=ctx.access_token)
        r.data["x"] = 1
        r.data.flush()
        got = json.loads(
            (ctx.assets_dir / "c.json").read_text(encoding="utf-8"))
        assert got == {"x": 1}

    def test_json_shared(self, reg, ctx):
        r = reg.resolve("json://assets/shared/foo/cfg.json", token=ctx.access_token)
        r.data["x"] = 1
        r.data.flush()
        got = json.loads(
            (ctx.assets_dir / "shared" / "foo" / "cfg.json")
            .read_text(encoding="utf-8"))
        assert got == {"x": 1}


class TestUrlBasesRunner:
    def test_two_bases_order(self, reg, ctx):
        _write(ctx.assets_dir / "local" / "sources" / "ns" / "src"
               / "constants.json",
               {"image_bases": ["http://a", "http://b/"]})
        r = reg.resolve(
            "url-bases://assets/sources/ns:src/@image_bases"
            "?path=1001/01.png", token=ctx.access_token)
        assert r.ok and r.kind == "urls"
        assert r.data == ["http://a/1001/01.png", "http://b/1001/01.png"]

    def test_strip_leading_slash(self, reg, ctx):
        _write(ctx.assets_dir / "c.json", {"bases": ["http://x"]})
        r = reg.resolve(
            "url-bases://assets/c.json$bases?path=/a/b.png", token=ctx.access_token)
        assert r.ok
        assert r.data == ["http://x/a/b.png"]

    def test_field_missing(self, reg, ctx):
        _write(ctx.assets_dir / "c.json", {})
        r = reg.resolve("url-bases://assets/c.json$bases?path=a", token=ctx.access_token)
        assert not r.ok
        assert "字段不存在" in r.data["message"]

    def test_field_not_a_list(self, reg, ctx):
        _write(ctx.assets_dir / "c.json", {"bases": "not-a-list"})
        r = reg.resolve("url-bases://assets/c.json$bases?path=a", token=ctx.access_token)
        assert not r.ok
        assert "只接受列表" in r.data["message"]


class TestDispatch:
    def test_unknown_combination(self, reg, ctx):
        r = reg.resolve("bogus://assets/cache/x", token=ctx.access_token)
        assert not r.ok
        assert "不支持" in r.data["message"]

    def test_unknown_origin(self, reg, ctx):
        r = reg.resolve("get://bogus/foo", token=ctx.access_token)
        assert not r.ok
        assert "不支持" in r.data["message"] or "未知" in r.data["message"]

    def test_via_facade(self, reg, ctx):
        _write(ctx.assets_dir / "c.json", {"x": 1})
        facade = UriFacade(reg, ctx.access_token)
        r = facade.resolve("get://assets/c.json$x")
        assert r.ok and r.data == 1

    def test_facade_send(self, reg, ctx):
        _write(ctx.assets_dir / "c.json", {"x": 1})
        facade = UriFacade(reg, ctx.access_token)
        r = facade.send("get", "assets/c.json$x")
        assert r.ok and r.data == 1

    def test_params_merge_into_query(self, reg, ctx):
        _write(ctx.assets_dir / "c.json", {"bases": ["http://a"]})
        facade = UriFacade(reg, ctx.access_token)
        r = facade.resolve("url-bases://assets/c.json$bases",
                           path="1001/01.png")
        assert r.ok
        assert r.data == ["http://a/1001/01.png"]


class TestDefaultRegistryBuiltins:
    def test_builtins_registered(self):
        reset_default_registry()
        try:
            reg = get_default_registry()
            for runner, origin in (
                ("get",       "assets"),
                ("get",       "content"),
                ("get",       "external"),
                ("get",       "config"),
                ("get",       "task"),
                ("get",       "security"),
                ("library",   "content"),
                ("read",      "assets"),
                ("open",      "assets"),
                ("json",      "assets"),
                ("url-bases", "assets"),
            ):
                assert reg.has(runner, origin), f"{runner}://{origin} 未注册"
        finally:
            reset_default_registry()


class TestLibraryRunner:
    """library://content：只接受 Chapter，query 是只读白名单。"""

    @staticmethod
    def _with_lib(patch_env):
        patch_env(lib=SimpleNamespace(
            get_md=lambda rel, token="": {"path": rel, "title": "T"},
            children=lambda rel, o, l: {"children": [rel], "total": 1},
            search=lambda q, o, l: {"items": [q], "total": 1},
            iter_children=lambda rel, o, l: ChildrenStream(1, iter([rel])),
            iter_search=lambda q, o, l: SearchStream(1, iter([q])),
            count_paths=lambda rels: {rels[0]: 7} if rels else {},
        ))

    def test_children(self, reg, ctx, patch_env):
        self._with_lib(patch_env)
        r = reg.resolve("library://content/a/b?query=children", token=ctx.access_token)
        assert r.ok and r.kind == "value"
        assert r.data == {"children": ["a/b"], "total": 1}

    def test_children_iter_returns_lazy_stream(self, reg, ctx, patch_env):
        """``iter=1``：返回惰性流（handler 逐行写出），而不是整包视图。"""
        self._with_lib(patch_env)
        r = reg.resolve("library://content/a/b?query=children&iter=1&limit=0",
                        token=ctx.access_token)
        assert r.ok and r.kind == "stream"
        assert isinstance(r.data, ChildrenStream)
        assert r.data.total == 1
        assert list(r.data.items) == ["a/b"]

    def test_search_iter_returns_lazy_stream(self, reg, ctx, patch_env):
        self._with_lib(patch_env)
        r = reg.resolve(
            "library://content/?query=search&iter=1&q=%E6%B5%8B&limit=0",
            token=ctx.access_token)
        assert r.ok and r.kind == "stream"
        assert isinstance(r.data, SearchStream)
        assert list(r.data.items) == ["测"]

    def test_dirview_query_rejected(self, reg, ctx, patch_env):
        """dirview 已移除：query 白名单不再接受它（目录页改 node + chapter）。"""
        self._with_lib(patch_env)
        r = reg.resolve("library://content/a?query=dirview",
                        token=ctx.access_token)
        assert not r.ok
        assert "不支持的 query" in r.data["message"]

    def test_search(self, reg, ctx, patch_env):
        self._with_lib(patch_env)
        r = reg.resolve("library://content/?query=search&q=%E6%B5%8B", token=ctx.access_token)
        assert r.ok and r.data == {"items": ["测"], "total": 1}

    def test_count(self, reg, ctx, patch_env):
        self._with_lib(patch_env)
        r = reg.resolve("library://content/a?query=count", token=ctx.access_token)
        assert r.ok and r.data == {"counts": {"a": 7}}

    def test_bad_query_rejected(self, reg, ctx, patch_env):
        self._with_lib(patch_env)
        r = reg.resolve("library://content/a?query=rmtree", token=ctx.access_token)
        assert not r.ok
        assert "不支持的 query" in r.data["message"]

    def test_non_chapter_rejected(self):
        """Runner 只判断内容类型：不是 Chapter 就报错，不去猜。"""
        from src.resource.runners import LibraryRunner
        r = LibraryRunner().run(Path("x"), {"query": "children"}, None)
        assert not r.ok
        assert "Chapter" in r.data["message"]


class TestConfigOrigin:
    @staticmethod
    def _with_cfg(patch_env):
        patch_env(config=SimpleNamespace(
            require_formats=lambda: [{"name": "epub"}],
            export_config_files=[],
        ))

    def test_formats_value(self, reg, ctx, patch_env):
        self._with_cfg(patch_env)
        r = reg.resolve("get://config/exports$formats", token=ctx.access_token)
        assert r.ok and r.kind == "value"
        assert r.data == [{"name": "epub"}]

    def test_config_jsonfile(self, reg, ctx, patch_env):
        self._with_cfg(patch_env)
        r = reg.resolve("get://config/exports", token=ctx.access_token)
        assert r.ok and r.kind == "json"
        assert isinstance(r.data, JsonFile)
        assert r.data["formats"] == [{"name": "epub"}]

    def test_unknown_config(self, reg, ctx, patch_env):
        self._with_cfg(patch_env)
        r = reg.resolve("get://config/nope", token=ctx.access_token)
        assert not r.ok
        assert "未知 config" in r.data["message"]


class TestFontsOrigin:
    """``fonts/local``：本机字体清单（导出面板字体候选值的来源）。"""

    @staticmethod
    def _fake(monkeypatch):
        from src.resource import fonts
        monkeypatch.setattr(fonts, "local_fonts", lambda **kw: [
            {"family": "宋体", "path": "C:/f/simsun.ttc",
             "index": 0, "cjk": True}])

    def test_local_list(self, reg, ctx, make_token, monkeypatch):
        self._fake(monkeypatch)
        tok = make_token(["get://fonts/**"], note="fonts-test")
        r = reg.resolve("get://fonts/local", token=tok)
        assert r.ok and r.kind == "value"
        assert r.data[0]["family"] == "宋体"

    def test_unknown_resource(self, reg, ctx, make_token):
        tok = make_token(["get://fonts/**"], note="fonts-test")
        r = reg.resolve("get://fonts/remote", token=tok)
        assert not r.ok
        assert r.data["code"] == "not_found"

    def test_needs_permission(self, reg, ctx, make_token):
        narrow = make_token(["get://content/**"], note="narrow")
        r = reg.resolve("get://fonts/local", token=narrow)
        assert not r.ok
        assert r.data["code"] == "unauthorized"


class TestContributionAllLayer:
    """``contribution/all/info/module/<ns>/<id>[/<字段>]``：登记项合并读。

    承接退役的 ``get://modules/<ns>:<bare>`` —— 模块能力视图现在是登记项视图的
    ``data`` 字段，字段下钻也钻它。
    """

    @staticmethod
    def _with_cfg(patch_env):
        patch_env(config=SimpleNamespace(plugin_registry=None))

    @pytest.fixture
    def tok(self, make_token):
        return make_token(["get://contribution/all/**"], note="contrib-all")

    def test_view(self, reg, ctx, patch_env, tok):
        self._with_cfg(patch_env)
        r = reg.resolve(
            "get://contribution/all/info/module/builtin/docx-render",
            token=tok)
        assert r.ok and r.kind == "content"      # 登记项视图（dict 型内容）
        assert (r.data["id"], r.data["kind"]) == ("builtin:docx-render",
                                                 "module")
        view = r.data["data"]                    # 载荷 = ModuleView
        assert view["qualified_name"] == "builtin:docx-render"
        assert "font" in view["user_params"]

    def test_field_path(self, reg, ctx, patch_env, tok):
        self._with_cfg(patch_env)
        r = reg.resolve(
            "get://contribution/all/info/module/builtin/txt-render"
            "/user_params", token=tok)
        assert r.ok and r.kind == "value"
        assert r.data == ["encoding"]

        enc = reg.resolve(
            "get://contribution/all/info/module/builtin/txt-render"
            "/params_schema/properties/encoding", token=tok)
        assert enc.ok and enc.data["type"] == "string"   # 逐段下钻到属性

    def test_dollar_path_is_synonym(self, reg, ctx, patch_env, tok):
        self._with_cfg(patch_env)
        r = reg.resolve(
            "get://contribution/all/info/module/builtin/txt-render$user_params",
            token=tok)
        assert r.ok and r.data == ["encoding"]

    def test_unknown_module(self, reg, ctx, patch_env, tok):
        self._with_cfg(patch_env)
        r = reg.resolve("get://contribution/all/info/module/builtin/nope",
                        token=tok)
        assert not r.ok
        assert r.data["code"] == "not_found"

    def test_unknown_field(self, reg, ctx, patch_env, tok):
        self._with_cfg(patch_env)
        r = reg.resolve(
            "get://contribution/all/info/module/builtin/txt-render/nope",
            token=tok)
        assert not r.ok
        assert r.data["code"] == "not_found"

    def test_needs_permission(self, reg, ctx, patch_env, make_token):
        """能力视图同样走唯一鉴权点：默认权限含 all 只读面，窄 token 读不到。"""
        self._with_cfg(patch_env)
        narrow = make_token(["get://content/**"], note="narrow")
        r = reg.resolve(
            "get://contribution/all/info/module/builtin/txt-render",
            token=narrow)
        assert not r.ok
        assert r.data["code"] == "unauthorized"

    def test_retired_modules_uri_is_unauthorized(self, reg, ctx, patch_env, tok):
        """旧面已退役：``get://modules/...`` 连鉴权都过不了（不在任何权限面里）。

        这也顺带钉住「鉴权先于 path 解析」的顺序：未授权时不碰 origin，
        不会泄露「这个 origin 还在不在」。
        """
        self._with_cfg(patch_env)
        r = reg.resolve("get://modules/builtin:docx-render", token=tok)
        assert not r.ok and r.data["code"] == "unauthorized"


class TestTaskOrigin:
    """task：new 由 origin 创建并返回 URI；item 返回 JsonFile / value / Path。"""

    def test_new_then_item(self, reg, ctx, patch_env, monkeypatch):
        from src.resource import origins

        monkeypatch.setattr(origins, "_start_export",
                            lambda *a, **k: None)
        patch_env(lib=object())

        r = reg.resolve("get://task/new/export/EPUB", token=ctx.access_token,
                        targets=[{"path": "a", "kind": "md"}])
        assert r.ok and r.kind == "url"
        tid = str(r.data).rsplit("/", 1)[-1]
        try:
            assert tid in origins.TASKS

            item = reg.resolve(f"get://task/item/export/{tid}", token=ctx.access_token)
            assert item.ok and isinstance(item.data, JsonFile)

            state = reg.resolve(f"get://task/item/export/{tid}$state", token=ctx.access_token)
            assert state.ok and state.data == "running"

            p = ctx.assets_dir / "a.epub"
            p.write_bytes(b"PK")
            origins.TASKS[tid]["files"] = {"a.epub": p}
            f = reg.resolve(f"get://task/item/export/{tid}/a.epub", token=ctx.access_token)
            assert f.ok and f.kind == "open"
            with f.data as fh:
                assert fh.read() == b"PK"
        finally:
            origins.TASKS.pop(tid, None)

    def test_finished_task_is_json_serializable(self, reg, ctx, patch_env):
        """产物字典存字符串路径：task data 要能当 JsonFile 序列化（不炸 Path）。

        回归：导出完成后 ``/api/export/status``（= ``task/item`` 的 JsonFile）
        曾因 ``files`` 里是 ``Path`` 而 500。
        """
        from src.resource import origins

        patch_env(lib=object())
        tid = "task-json"
        origins.TASKS[tid] = {
            "state": "done", "done": 1, "total": 1, "current": "", "error": "",
            "files": {"a.txt": str(ctx.assets_dir / "a.txt")},
        }
        try:
            item = reg.resolve(f"get://task/item/export/{tid}",
                               token=ctx.access_token)
            assert item.ok and isinstance(item.data, JsonFile)
            data = item.data                      # JsonFile → JSON round-trip
            assert data["files"]["a.txt"].endswith("a.txt")
            # 下载分支仍能包回 Path 并打开
            (ctx.assets_dir / "a.txt").write_text("x", encoding="utf-8")
            f = reg.resolve(f"get://task/item/export/{tid}/a.txt",
                            token=ctx.access_token)
            assert f.ok and f.kind == "open"
            with f.data as fh:
                assert fh.read() == b"x"
        finally:
            origins.TASKS.pop(tid, None)

    def test_product_outside_export_dir_rejected(self, reg, ctx, patch_env,
                                                 tmp_path):
        """产物越出 export_dir（task data 被写坏）→ 拒绝，不越界读文件。"""
        from src.resource import origins

        patch_env(lib=object())
        outside = tmp_path / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        tid = "task-escape"
        origins.TASKS[tid] = {
            "state": "done", "done": 1, "total": 1, "current": "", "error": "",
            "files": {"x.txt": str(outside)},
        }
        try:
            r = reg.resolve(f"get://task/item/export/{tid}/x.txt",
                            token=ctx.access_token)
            assert not r.ok
            assert r.data["code"] == "malformed"
        finally:
            origins.TASKS.pop(tid, None)

    def test_missing_task(self, reg, ctx, patch_env):
        from src.resource import origins
        patch_env(lib=object())
        r = reg.resolve("get://task/item/export/nosuchtask", token=ctx.access_token)
        assert not r.ok
        assert "任务不存在" in r.data["message"]
        origins.TASKS.pop("nosuchtask", None)


# --------------------------------------------------------------------------- #
# 导出子 token 的 TTL：不得晚于父（网页 token 是短有效期）
# --------------------------------------------------------------------------- #

class TestExportTokenTtl:
    """网页导出由**浏览器 token** 派生子 token：父只有 10 分钟 / 24 小时，
    固定 30 分钟的 TTL 会被 derive 拒掉（网页导出直接起不来）。"""

    def test_clamped_to_parent_remaining(self, root_token):
        from src.resource.origins import (_EXPORT_PERMISSIONS,
                                          _derive_export_token)
        from src.security import TokenKind, get_default_security

        sec = get_default_security()
        parent = sec.derive(root_token, _EXPORT_PERMISSIONS,
                            kind=TokenKind.PERSISTENT, ttl=60, note="p")
        child = _derive_export_token(parent, ttl=30 * 60.0)   # 比父的寿命长
        assert child is not None, "父只剩 60 秒时也必须能派生（夹紧后）"
        p_info, c_info = sec.lookup(parent), sec.lookup(child)
        assert p_info is not None and c_info is not None
        assert 0 < c_info.expires_at <= p_info.expires_at

    def test_parent_without_expiry_keeps_ttl(self, root_token):
        """父不过期（ROOT 口径）时保持原 TTL，不缩水。"""
        import time

        from src.resource.origins import (_EXPORT_PERMISSIONS,
                                          _derive_export_token)
        from src.security import get_default_security

        sec = get_default_security()
        child = _derive_export_token(root_token, ttl=30 * 60.0)
        assert child is not None
        info = sec.lookup(child)
        assert info is not None
        assert info.expires_at - time.time() > 25 * 60

    def test_expired_parent_yields_none(self, root_token):
        """父已过期：不派生（导出会以 401 失败），而不是抛 ValueError。"""
        from src.resource.origins import (_EXPORT_PERMISSIONS,
                                          _derive_export_token)
        from src.security import TokenKind, get_default_security

        sec = get_default_security()
        parent = sec.derive(root_token, _EXPORT_PERMISSIONS,
                            kind=TokenKind.PERSISTENT, ttl=0.01)
        time.sleep(0.05)
        assert _derive_export_token(parent, ttl=30 * 60.0) is None