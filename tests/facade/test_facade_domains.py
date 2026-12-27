# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""config / fonts / external / tasks / tokens / contributions 子域的 URI 映射。"""
from __future__ import annotations

import json
from typing import Any

import pytest

from lectora.facade import Facade, FacadeMalformed
from lectora.utils.json_file import JsonFile
from lectora.components.resource.uri import Response
from lectora.components.security import Token, TokenKind


class _Recorder:
    def __init__(self, response: Response | None = None) -> None:
        self.calls: list[tuple[str, Any, dict]] = []
        self.response = response or Response(kind="value", data="ok")

    def resolve(self, uri: str, *, token: Any = None,
                **params: Any) -> Response:
        self.calls.append((uri, token, params))
        return self.response

    @property
    def last(self) -> tuple[str, Any, dict]:
        return self.calls[-1]


@pytest.fixture
def token() -> Token:
    return Token("app", "abc", TokenKind.RUNTIME)


@pytest.fixture
def rec() -> _Recorder:
    return _Recorder()


@pytest.fixture
def facade(token, rec) -> Facade:
    return Facade(token, registry=rec)


class TestConfig:
    def test_exports(self, facade, rec):
        facade.config.exports()
        assert rec.last[0] == "get://config/exports"

    def test_formats(self, facade, rec):
        facade.config.formats()
        assert rec.last[0] == "get://config/exports$formats"

    def test_field(self, facade, rec):
        facade.config.field("formats.0.name")
        assert rec.last[0] == "get://config/exports$formats.0.name"


class TestFonts:
    def test_local(self, facade, rec):
        facade.fonts.local()
        assert rec.last[0] == "get://fonts/local"


class TestExternal:
    def test_url_is_encoded(self, facade, rec):
        facade.external.url("http://example.com/a b?x=1")
        assert rec.last[0] == (
            "get://external/http%3A%2F%2Fexample.com%2Fa%20b%3Fx%3D1")


class TestTasks:
    def test_list(self, facade, rec):
        facade.tasks.list(kind="export", state="done")
        assert rec.last == ("get://task/list", facade.token,
                            {"kind": "export", "state": "done"})

    def test_get_unwraps_jsonfile(self, facade, rec, tmp_path):
        rec.response = Response(kind="json",
                                data=JsonFile(tmp_path / "t.json", {"state": "done"}))
        assert facade.tasks.get("export", "k1") == {"state": "done"}
        assert rec.last[0] == "get://task/item/export/k1"

    def test_field(self, facade, rec):
        facade.tasks.field("export", "k1", "state")
        assert rec.last[0] == "get://task/item/export/k1$state"

    def test_open_file(self, facade, rec):
        facade.tasks.open_file("export", "k1", "a.docx")
        assert rec.last[0] == "get://task/item/export/k1/a.docx"

    def test_types(self, facade, rec):
        rec.response = Response(kind="value",
                                data=[{"id": "export", "label": "导出",
                                       "description": ""}])
        assert facade.tasks.types()[0]["id"] == "export"
        assert rec.last[0] == "get://task/types"

    def test_schema(self, facade, rec):
        rec.response = Response(kind="value", data={"id": "export"})
        facade.tasks.schema("export", params={"format": "docx"})
        assert rec.last[0] == "get://task/type/export/schema"
        assert rec.last[2] == {"params": {"format": "docx"}}

    def test_create(self, facade, rec):
        rec.response = Response(kind="value", data={"type": "update",
                                                    "tasks": []})
        out = facade.tasks.create("update", params={"jobs": 2},
                                  copy_to="/out")
        assert out["type"] == "update"
        assert rec.last[0] == "get://task/create/update"
        assert rec.last[2] == {"params": {"jobs": 2}, "copy_to": "/out"}

    def test_create_minimal(self, facade, rec):
        rec.response = Response(kind="value", data={"type": "export"})
        facade.tasks.create("export")
        assert rec.last[0] == "get://task/create/export"
        assert rec.last[2] == {"params": {}}

    def test_cancel(self, facade, rec):
        rec.response = Response(kind="value", data={"state": "cancelled"})
        assert facade.tasks.cancel("export", "k1")["state"] == "cancelled"
        assert rec.last[0] == "get://task/cancel/export/k1"

    def test_delete(self, facade, rec):
        rec.response = Response(kind="value", data=True)
        assert facade.tasks.delete("export", "k1") is True
        assert rec.last[0] == "get://task/delete/export/k1"


class TestTokens:
    NAME = "app"

    def test_list(self, facade, rec):
        facade.tokens.list(name="app", kind=TokenKind.RUNTIME)
        assert rec.last == ("get://security/tokens/list", facade.token,
                            {"name": "app", "kind": "runtime"})

    def test_list_no_filter(self, facade, rec):
        facade.tokens.list()
        assert rec.last[2] == {}

    def test_query(self, facade, rec, token):
        facade.tokens.query(token)
        assert rec.last[0] == f"get://security/tokens/query/{self.NAME}"

    def test_query_self(self, facade, rec):
        facade.tokens.query_self()
        assert rec.last[0] == "get://security/tokens/query/@self"

    def test_query_digest(self, facade, rec):
        facade.tokens.query_digest("abcdef0123")
        assert rec.last[0] == "get://security/tokens/query/@digest/abcdef0123"

    def test_derive(self, facade, rec):
        rec.response = Response(kind="value", data="runtime:app:x")
        out = facade.tokens.derive(TokenKind.RUNTIME, "app",
                                   ["get://content/**"], ttl=60, note="n")
        assert out == "runtime:app:x"
        assert rec.last[0] == "get://security/tokens/derive/runtime/app"
        assert rec.last[2] == {"permissions": "get://content/**",
                               "ttl": 60, "note": "n"}

    def test_derive_auto_name(self, facade, rec):
        """``name=None`` 是取值不是默认值：URI 不带尾部斜杠。"""
        facade.tokens.derive(TokenKind.RUNTIME, None, ["get://content/**"])
        assert rec.last[0] == "get://security/tokens/derive/runtime"

    def test_derive_accepts_comma_string(self, facade, rec):
        facade.tokens.derive("ephemeral", "z", "a://b/** , c://d/**")
        assert rec.last[2]["permissions"] == "a://b/**,c://d/**"

    def test_derive_rejects_empty_permissions(self, facade, rec):
        with pytest.raises(FacadeMalformed):
            facade.tokens.derive(TokenKind.RUNTIME, "app", [])
        assert rec.calls == []

    def test_test(self, facade, rec, token):
        rec.response = Response(kind="value", data=True)
        assert facade.tokens.test(token, "get://content/x") is True
        assert rec.last[0] == (
            f"get://security/tokens/test/{self.NAME}"
            "?uri=get%3A%2F%2Fcontent%2Fx")
        assert rec.last[2] == {}

    def test_test_self(self, facade, rec):
        rec.response = Response(kind="value", data=False)
        assert facade.tokens.test_self("get://content/x") is False
        assert rec.last[0] == (
            "get://security/tokens/test/@self?uri=get%3A%2F%2Fcontent%2Fx")

    def test_covers(self, facade, rec, token):
        rec.response = Response(kind="value", data=True)
        assert facade.tokens.covers(token, ["a", "b"]) is True
        assert rec.last[0] == f"get://security/tokens/covers/{self.NAME}"
        assert rec.last[2] == {"permissions": "a,b"}

    def test_covers_self(self, facade, rec):
        rec.response = Response(kind="value", data=False)
        assert facade.tokens.covers_self(["a"]) is False
        assert rec.last[0] == "get://security/tokens/covers/@self"

    def test_renew(self, facade, rec, token):
        facade.tokens.renew(token)
        assert rec.last[0] == f"get://security/tokens/renew/{self.NAME}"

    def test_renew_self(self, facade, rec):
        facade.tokens.renew_self()
        assert rec.last[0] == "get://security/tokens/renew/@self"

    def test_revoke(self, facade, rec):
        rec.response = Response(kind="value", data=True)
        assert facade.tokens.revoke("browse") is True
        assert rec.last[0] == "get://security/tokens/revoke/browse"

    def test_revoke_nested_name(self, facade, rec):
        rec.response = Response(kind="value", data=True)
        assert facade.tokens.revoke("browse/sub") is True
        assert rec.last[0] == "get://security/tokens/revoke/browse/sub"

    def test_revoke_self(self, facade, rec):
        rec.response = Response(kind="value", data=True)
        assert facade.tokens.revoke_self() is True
        assert rec.last[0] == "get://security/tokens/revoke/@self"

    def test_prune(self, facade, rec):
        rec.response = Response(kind="value", data=3)
        assert facade.tokens.prune() == 3
        assert rec.last[0] == "get://security/tokens/prune"


class TestContributions:
    def test_list_all(self, facade, rec):
        facade.contributions.list()
        assert rec.last[0] == "get://contribution/all/list"

    def test_list_filtered(self, facade, rec):
        facade.contributions.list(layer="static", kind="pipeline.module", ns="lectora")
        assert rec.last[0] == (
            "get://contribution/static/list/pipeline.module/lectora")

    def test_list_ns_requires_kind(self, facade, rec):
        with pytest.raises(FacadeMalformed):
            facade.contributions.list(ns="lectora")
        assert rec.calls == []

    def test_list_unknown_layer(self, facade, rec):
        with pytest.raises(FacadeMalformed):
            facade.contributions.list(layer="nope")
        assert rec.calls == []

    def test_info(self, facade, rec):
        facade.contributions.info("pipeline.module", "lectora", "update-library")
        assert rec.last[0] == (
            "get://contribution/all/info/pipeline.module/lectora/update-library")

    def test_field(self, facade, rec):
        facade.contributions.field("pipeline.module", "lectora", "x", "io.input")
        assert rec.last[0] == (
            "get://contribution/all/info/pipeline.module/lectora/x$io.input")

    def test_add(self, facade, rec):
        item = {"id": "plug:b", "path": "T/b/"}
        facade.contributions.add("source", "plug", "b", item,
                                 name="书", description="说明")
        assert rec.last[0] == "get://contribution/dynamic/new/source/plug/b"
        assert json.loads(rec.last[2]["data"]) == item
        assert rec.last[2]["name"] == "书"
        assert rec.last[2]["description"] == "说明"

    def test_remove(self, facade, rec):
        rec.response = Response(kind="value", data={"removed": True})
        assert facade.contributions.remove("source", "plug", "b")["removed"] is True
        assert rec.last[0] == "get://contribution/dynamic/remove/source/plug/b"
