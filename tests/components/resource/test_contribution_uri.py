# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``get://contribution/...``：统一登记项的 URI 管理面。

- **静态层**（内置 + 插件声明）只读：``list`` / ``info``，含 ``module/builtin/*``；
- **动态层**（``data/plugins/<ns>/contributions.json``）可增删，且写入必须
  **显式授权**：权限模式 + 可写类别白名单 + 命名空间第二道约束；
- 语义：视图 ``id`` = ``ns:bare``、同标识覆盖、缺条目报 ``not_found``。
"""
from __future__ import annotations

import json
import urllib.parse


import pytest

from lectora.utils.identifier import Identifier
from lectora.components.catalog.kinds import SOURCE_KIND
from lectora.components.contribution import source_plugin
from lectora.components.contribution.builtins import register_builtin_kinds
from lectora.components.contribution.registry import Contributions
from lectora.components.module.kinds import MODULE_KIND
from lectora.components.security import (DEFAULT_PERMISSIONS, TokenKind)
from lectora.core.session import Session
from lectora.components.paths.component import PathsComponent
from lectora.components.security.component import SecurityComponent
from lectora.components.resource.component import UriRegistryComponent

ITEM = {"description": "脚本加的书", "path": "T/b/",
        "pipeline": [{"module": "plug:noop", "params": {}}]}


def _reg() -> Contributions:
    """带两份静态贡献的登记表（模拟「插件已加载」）。"""
    reg = Contributions()
    register_builtin_kinds(reg)
    with reg.transaction("plug"):
        reg.contribute(
            SOURCE_KIND.id, Identifier("plug", "book-1"), {"stub": True},
            description="插件自带", source=source_plugin("plug"))
        reg.contribute(
            MODULE_KIND.id, Identifier("plug", "noop"), {"stub": True},
            description="插件的模块", source=source_plugin("plug"))
    return reg


@pytest.fixture
def env(app_env):
    """装好的环境；``session.get[PluginRegistryComponent]()`` 里放一份静态贡献。"""
    return app_env(contributions=_reg())


def _resolve(uri: str, token=None, **params):
    return Session.current().get[UriRegistryComponent]().resolve(uri, token=token, **params)


def _token(root, perms=("get://contribution/dynamic/new/source/plug/*",)):
    return Session.current().get[SecurityComponent]().derive(root, list(perms),
                                         kind=TokenKind.EPHEMERAL,
                                         name="app", ttl=60)


def _raw(env) -> dict:
    p = env.get[PathsComponent]().data_dir / "plugins" / "plug" / "contributions.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def _new(env, token, name: str = "book-2", **params):
    return _resolve(f"get://contribution/dynamic/new/source/plug/{name}",
                    token, **params)


# --------------------------------------------------------------------------- #
# 注册
# --------------------------------------------------------------------------- #

class TestRegistered:
    def test_get_runner_registered(self):
        assert Session.current().get[UriRegistryComponent]().has("get", "contribution") is True

    def test_no_other_op(self):
        """管理面统一走 ``get``（与 ``get × security`` 同例），不新增 op。"""
        assert Session.current().get[UriRegistryComponent]().has("delete", "contribution") is False


# --------------------------------------------------------------------------- #
# 静态层（只读）
# --------------------------------------------------------------------------- #

class TestStatic:
    def test_list_builtin_modules(self, env, root_token):
        resp = _resolve("get://contribution/static/list/pipeline.module/lectora",
                        root_token)
        assert resp.ok
        ids = [c["id"] for c in resp.data]
        assert "lectora:update-library" in ids
        assert all(c["source"] == "lectora" for c in resp.data)

    def test_info_builtin_module(self, env, root_token):
        """用户举的例子：``static/info/pipeline.module/lectora/update-library``。"""
        resp = _resolve("get://contribution/static/info/pipeline.module/lectora/"
                        "update-library", root_token)
        assert resp.ok
        c = resp.data
        # id = 唯一标识；name = 人读名（**不是** id 的那一截）；desc = 说明
        assert (c["id"], c["ns"], c["kind"]) == (
            "lectora:update-library", "lectora", MODULE_KIND.id.qualified)
        assert c["name"]                 # 人读名（内置模块也已补）
        assert c["name"] != c["id"]      # 不许把 id 当 name
        assert c["desc"]                 # 来自 ModuleManifest.description
        assert c["source"] == "lectora"

    def test_list_plugin_declarations(self, env, root_token):
        resp = _resolve("get://contribution/static/list/source/plug",
                        root_token)
        assert [c["id"] for c in resp.data] == ["plug:book-1"]
        assert resp.data[0]["desc"] == "插件自带"
        assert resp.data[0]["source"] == "plugin:plug"

    def test_list_all_kinds(self, env, root_token):
        resp = _resolve("get://contribution/static/list", root_token)
        assert {c["kind"] for c in resp.data} >= {MODULE_KIND.id.qualified, SOURCE_KIND.id.qualified}

    def test_info_plugin_source(self, env, root_token):
        resp = _resolve("get://contribution/static/info/source/plug/book-1",
                        root_token)
        assert resp.ok and resp.data["id"] == "plug:book-1"

    def test_info_missing(self, env, root_token):
        resp = _resolve("get://contribution/static/info/source/plug/nope",
                        root_token)
        assert not resp.ok and resp.data["code"] == "not_found"

    def test_static_is_read_only(self, env, root_token):
        """``static`` 层没有写动作（动词表第一道就挡）。"""
        resp = _resolve("get://contribution/static/new/source/plug/x",
                        root_token, data=dict(ITEM))
        assert not resp.ok and resp.data["code"] == "malformed"

    def test_unknown_kind(self, env, root_token):
        resp = _resolve("get://contribution/static/list/widgets", root_token)
        assert not resp.ok and resp.data["code"] == "malformed"

    @pytest.mark.parametrize("uri", [
        "get://contribution/static",
        "get://contribution/nope/list",
        "get://contribution/static/list/pipeline.module/a/b/c",
        "get://contribution/static/info/source/plug",
    ])
    def test_bad_shape(self, env, root_token, uri):
        resp = _resolve(uri, root_token)
        assert not resp.ok and resp.data["code"] == "malformed", uri

    def test_static_excludes_dynamic(self, env, root_token):
        """两层是分开的视图：动态写进去的条目不出现在静态层。"""
        assert _new(env, _token(root_token), data=dict(ITEM)).ok
        resp = _resolve("get://contribution/static/list/source/plug",
                        root_token)
        assert [c["id"] for c in resp.data] == ["plug:book-1"]


# --------------------------------------------------------------------------- #
# 动态层（可增删）
# --------------------------------------------------------------------------- #

class TestDynamic:
    def test_list_empty_initially(self, env, root_token):
        resp = _resolve("get://contribution/dynamic/list/source/plug",
                        root_token)
        assert resp.ok and resp.data == []

    def test_new_with_json_text(self, env, root_token):
        resp = _new(env, _token(root_token), data=json.dumps(ITEM))
        assert resp.ok
        c = resp.data
        assert (c["id"], c["source"], c["replaced"]) == (
            "plug:book-2", "dynamic:plug", False)
        assert _raw(env)["lectora:source"][0]["id"] == "plug:book-2"

    def test_new_with_object_payload(self, env, root_token):
        """``ctx.uri.resolve`` 直接传对象也认（脚本上下文就这么调）。"""
        resp = _new(env, _token(root_token), data=dict(ITEM))
        assert resp.ok and resp.data["id"] == "plug:book-2"

    def test_new_via_uri_query(self, env, root_token):
        """形状全在 URI 里（``?description=…&data=…``）；条目自带描述优先。"""
        uri = ("get://contribution/dynamic/new/source/plug/book-9"
               "?description=" + urllib.parse.quote("URL 里的描述")
               + "&data=" + urllib.parse.quote(json.dumps(ITEM)))
        resp = _resolve(uri, _token(root_token))
        assert resp.ok and resp.data["id"] == "plug:book-9"
        assert _raw(env)["lectora:source"][0]["description"] == "脚本加的书"

    def test_new_replaces_same_ident(self, env, root_token):
        tok = _token(root_token)
        _new(env, tok, data=dict(ITEM))
        resp = _new(env, tok, data=dict(ITEM))
        assert resp.data["replaced"] is True
        assert len(_raw(env)["lectora:source"]) == 1

    def test_description_fills_missing(self, env, root_token):
        item = {k: v for k, v in ITEM.items() if k != "description"}
        resp = _new(env, _token(root_token), data=item, description="补的描述")
        assert resp.ok
        assert _raw(env)["lectora:source"][0]["description"] == "补的描述"

    def test_info_and_list_see_it(self, env, root_token):
        _new(env, _token(root_token), data=dict(ITEM))
        got = _resolve("get://contribution/dynamic/info/source/plug/book-2",
                       root_token)
        assert got.ok and got.data["id"] == "plug:book-2"
        assert got.data["desc"] == "脚本加的书"
        assert got.data["name"] == ""           # 条目没写人读名 → 视图保持真空，
        #                                         回落 id 是**消费方**在展示层的事
        lst = _resolve("get://contribution/dynamic/list/source/plug",
                       root_token)
        assert [c["id"] for c in lst.data] == ["plug:book-2"]

    def test_list_without_ns_spans_all_plugins(self, env, root_token):
        """不带 ns → 枚举 ``data/plugins/*/contributions.json``。"""
        _new(env, _token(root_token), data=dict(ITEM))
        resp = _resolve("get://contribution/dynamic/list/source", root_token)
        assert [c["id"] for c in resp.data] == ["plug:book-2"]

    def test_remove(self, env, root_token):
        tok = _token(root_token, perms=[
            "get://contribution/dynamic/new/source/plug/*",
            "get://contribution/dynamic/remove/source/plug/*"])
        _new(env, tok, data=dict(ITEM))
        resp = _resolve(
            "get://contribution/dynamic/remove/source/plug/book-2", tok)
        assert resp.ok and resp.data["removed"] is True
        assert _raw(env) == {}
        assert _resolve("get://contribution/dynamic/list/source/plug",
                        root_token).data == []

    def test_remove_missing(self, env, root_token):
        tok = _token(root_token, perms=[
            "get://contribution/dynamic/remove/source/plug/*"])
        resp = _resolve(
            "get://contribution/dynamic/remove/source/plug/nope", tok)
        assert not resp.ok and resp.data["code"] == "not_found"

    def test_new_bad_json(self, env, root_token):
        resp = _new(env, _token(root_token), data="{ not json")
        assert resp.data["code"] == "malformed"
        assert _raw(env) == {}

    def test_new_missing_data(self, env, root_token):
        resp = _new(env, _token(root_token))
        assert resp.data["code"] == "malformed"

    def test_new_name_mismatch(self, env, root_token):
        """条目自带 ``name`` 与 URI 身份不一致 → 拒绝（URI 是权威）。"""
        resp = _new(env, _token(root_token),
                    data={**ITEM, "id": "plug:other"})
        assert resp.data["code"] == "malformed"

    def test_new_requires_ident(self, env, root_token):
        """缺 ns/bare → 形态错（用**宽权限**凭证，才轮到 origin 报形态）。"""
        resp = _resolve("get://contribution/dynamic/new/source/plug",
                        _token(root_token,
                               perms=["get://contribution/dynamic/**"]),
                        data=dict(ITEM))
        assert resp.data["code"] == "malformed"

    def test_unauthorized_before_path_parse(self, env, root_token):
        """窄权限凭证连「形态错在哪」都看不到：**鉴权先于 path 解析**
        （``UriRegistry.resolve`` 的既定顺序，未授权不碰 origin、不泄露布局）。"""
        resp = _resolve("get://contribution/dynamic/new/source/plug",
                        _token(root_token), data=dict(ITEM))
        assert resp.data["code"] == "unauthorized"


# --------------------------------------------------------------------------- #
# 鉴权：必须显式声明才动得了
# --------------------------------------------------------------------------- #

class TestAllLayer:
    """``all`` = 静态 + 动态**合并读**（同 id 动态覆盖静态），并支持字段下钻。

    模块清单与能力视图都在这里。
    """

    def test_merges_static_and_dynamic(self, env, root_token):
        assert _new(env, _token(root_token), name="book-2", data=dict(ITEM)).ok
        resp = _resolve("get://contribution/all/list/source/plug", root_token)
        assert [c["id"] for c in resp.data] == ["plug:book-1", "plug:book-2"]
        assert [c["source"] for c in resp.data] == ["plugin:plug",
                                                    "dynamic:plug"]

    def test_dynamic_overrides_static(self, env, root_token):
        """同 id 时动态层覆盖静态层 —— 与加载期 ``_merge_overlay`` 同一套语义。"""
        assert _new(env, _token(root_token), name="book-1",
                    data={"description": "本地覆盖"}).ok
        resp = _resolve("get://contribution/all/list/source/plug", root_token)
        assert [c["id"] for c in resp.data] == ["plug:book-1"]
        assert (resp.data[0]["source"], resp.data[0]["desc"]) == (
            "dynamic:plug", "本地覆盖")

    def test_includes_builtins(self, env, root_token):
        resp = _resolve("get://contribution/all/list", root_token)
        ids = {c["id"] for c in resp.data}
        assert ids >= {"lectora:update-library", "plug:book-1"}

    def test_list_can_filter_by_ns(self, env, root_token):
        resp = _resolve("get://contribution/all/list/pipeline.module/lectora",
                        root_token)
        assert resp.data and all(c["ns"] == "lectora" for c in resp.data)

    def test_info_drills_payload(self, env, root_token):
        """字段下钻钻的是**载荷**（module → ModuleView），两种写法同义。

        ``/a/b`` 逐段下钻；``$a.b`` 是**点路径**（与 task / json 面的老口径一致）。
        """
        r = _resolve("get://contribution/all/info/pipeline.module/lectora/txt-render"
                     "/user_params", root_token)
        assert r.ok and r.data == ["encoding"]
        d = _resolve("get://contribution/all/info/pipeline.module/lectora/txt-render"
                     "$params_schema.properties.encoding", root_token)
        assert d.ok and d.data["type"] == "string"

    def test_drill_only_for_info(self, env, root_token):
        r = _resolve("get://contribution/all/list/pipeline.module/lectora/extra/more",
                     root_token)
        assert not r.ok and r.data["code"] == "malformed"

    def test_info_without_drill_is_the_view(self, env, root_token):
        r = _resolve("get://contribution/all/info/pipeline.module/lectora/txt-render",
                     root_token)
        assert r.ok and r.data["kind"] == MODULE_KIND.id.qualified
        assert r.data["data"]["qualified_name"] == "lectora:txt-render"


class TestAuthorization:
    def test_no_token(self, env):
        resp = _resolve("get://contribution/static/list/pipeline.module")
        assert not resp.ok and resp.data["code"] == "unauthenticated"

    def test_default_permissions_do_not_cover_contribution(self, env,
                                                           root_token):
        """``get://contribution/...`` 不在任何默认权限集里。"""
        tok = Session.current().get[SecurityComponent]().derive(
            root_token, DEFAULT_PERMISSIONS, kind=TokenKind.RUNTIME,
            name="app", ttl=60)
        resp = _resolve("get://contribution/static/list/pipeline.module", tok)
        assert not resp.ok and resp.data["code"] == "unauthorized"

    def test_read_permission_cannot_write(self, env, root_token):
        """读权限（``static/**``）与写权限（``dynamic/new``）是两回事。"""
        tok = _token(root_token, perms=["get://contribution/static/**"])
        resp = _new(env, tok, data=dict(ITEM))
        assert resp.data["code"] == "unauthorized"
        assert _raw(env) == {}

    def test_other_namespace_needs_its_own_grant(self, env, root_token):
        tok = _token(root_token,
                     perms=["get://contribution/dynamic/new/source/other/*"])
        resp = _new(env, tok, data=dict(ITEM))
        assert resp.data["code"] == "unauthorized"
        assert _raw(env) == {}

    def test_ref_kind_rejected(self, env, root_token):
        """代码型类别不能经数据文件注入（可写类别白名单）。"""
        tok = _token(root_token, perms=["get://contribution/dynamic/new/**"])
        resp = _resolve("get://contribution/dynamic/new/script/plug/x", tok,
                        data={"ref": "scripts.x:SCRIPT"})
        assert resp.data["code"] == "unauthorized"
        assert "数据文件不得注入可执行引用" in resp.data["message"]

    def test_root_covers_everything(self, env, root_token):
        """ROOT（``*://**``）天然覆盖：宿主自己随时可读可写。"""
        assert _resolve("get://contribution/static/list/pipeline.module",
                        root_token).ok
        assert _new(env, root_token, data=dict(ITEM)).ok

    def test_registry_absent_falls_back_to_builtin(self, app_env, root_token):
        """没装 config / 没加载插件 → 静态层退化为「只有内置」，不报错。"""
        app_env()
        resp = _resolve("get://contribution/static/list/pipeline.module", root_token)
        assert resp.ok
        assert all(c["source"] == "lectora" for c in resp.data)
        assert _resolve("get://contribution/static/list/source",
                        root_token).data == []


class TestLabels:
    def test_source_vocabulary(self, env, root_token):
        """两层词汇与 URI 层名一一对应：``plugin:`` / ``dynamic:``。"""
        assert _resolve("get://contribution/static/list/source/plug",
                        root_token).data[0]["source"] == "plugin:plug"
        _new(env, _token(root_token), data=dict(ITEM))
        assert _resolve("get://contribution/dynamic/list/source/plug",
                        root_token).data[0]["source"] == "dynamic:plug"
