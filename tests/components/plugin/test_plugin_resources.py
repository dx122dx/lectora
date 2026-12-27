# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件 origin / runner 注册与 origin 额外鉴权。"""
from __future__ import annotations

import json
from pathlib import Path

from lectora.components.paths.component import PathsComponent
from lectora.components.plugin.component import (PluginRegistryComponent,
                                                 PluginViewComponent)
from lectora.components.plugin.loader import activate_plugin, load_plugins
from lectora.components.resource.component import UriRegistryComponent


def _write_plugin(session, marker: Path | None = None, *,
                  origins: dict | None = None,
                  runners: dict | None = None) -> str:
    paths = session.get[PathsComponent]()
    pid = "demo"
    folder = paths.plugin_code_dir / pid
    pkg = folder / "impl"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    marker_expr = f"Path({str(marker)!r})" if marker is not None else "None"
    source = f'''
import posixpath
from pathlib import Path
from lectora.components.resource.origin import Origin
from lectora.components.resource.uri import Response

CALLS = {marker_expr}

class DemoOrigin(Origin):
    def canonicalize(self, path):
        if path == "/bad-canon":
            return "relative"
        if path == "/reencode":
            return "/%2e%2e"
        norm = posixpath.normpath(path)
        return "/" if norm in ("", ".") else norm

    def resolve(self, path, params, token):
        return "value:" + path

    def authorize(self, request):
        if CALLS is not None:
            with CALLS.open("a", encoding="utf-8") as f:
                f.write(request.uri + "\\n")
        if request.path == "/secret":
            return "禁止访问"
        if request.path == "/explode":
            raise RuntimeError("policy boom")
        if request.path == "/badreturn":
            return True
        return None

class EchoRunner:
    def run(self, content, params, token):
        return Response(kind="value", data=content)

ORIGIN = DemoOrigin()
RUNNER = EchoRunner()
'''
    (pkg / "impl.py").write_text(source, encoding="utf-8")
    manifest = {
        "id": pid, "version": "1.0.0", "api_version": 2,
        "provides": {
            "lectora:uri.origin": origins if origins is not None
            else {"demo": "impl.impl:ORIGIN"},
            "lectora:uri.runner": runners if runners is not None
            else {"echo": {"ref": "impl.impl:RUNNER", "origins": ["demo"]}},
        },
    }
    (folder / "plugin.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    view = session.get[PluginViewComponent]()
    info = next(i for i in view.infos() if i.id == pid)
    view.mark_trusted(info)
    return pid


def _registry(session):
    return session.get[UriRegistryComponent]()


def test_plugin_origin_and_runner_resolve(session, make_token):
    pid = _write_plugin(session)
    registry = session.get[PluginRegistryComponent]()
    assert registry.status[pid] == "ok"
    tok = make_token(["echo://demo/**"])
    resp = _registry(session).resolve("echo://demo/hello", token=tok)
    assert resp.ok
    assert resp.data == "value:/hello"
    assert resp.uri is not None and resp.uri.path == "/hello"


def test_default_auth_denies_before_extra_authorizer(session, tmp_path,
                                                    make_token):
    calls = tmp_path / "calls.txt"
    _write_plugin(session, calls)
    session.get[PluginRegistryComponent]()
    tok = make_token(["get://content/**"])
    resp = _registry(session).resolve("echo://demo/ok", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "unauthorized"
    assert not calls.exists()


def test_extra_authorizer_denies_with_reason(session, tmp_path, make_token):
    calls = tmp_path / "calls.txt"
    _write_plugin(session, calls)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/**"])
    resp = _registry(session).resolve("echo://demo/secret", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "unauthorized"
    assert "禁止访问" in resp.data["message"]
    assert calls.read_text(encoding="utf-8").strip()


def test_extra_authorizer_exception_denies(session, make_token):
    _write_plugin(session)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/**"])
    resp = _registry(session).resolve("echo://demo/explode", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "unauthorized"
    assert "额外鉴权失败" in resp.data["message"]


def test_extra_authorizer_illegal_return_denies(session, make_token):
    _write_plugin(session)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/**"])
    resp = _registry(session).resolve("echo://demo/badreturn", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "unauthorized"


def test_canonicalization_happens_before_default_auth(session, tmp_path,
                                                      make_token):
    calls = tmp_path / "calls.txt"
    _write_plugin(session, calls)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/public/**"])
    resp = _registry(session).resolve(
        "echo://demo/public/../secret", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "unauthorized"
    assert not calls.exists()


def test_percent_encoded_path_cannot_bypass_extra_authorizer(session,
                                                             tmp_path, make_token):
    calls = tmp_path / "calls.txt"
    _write_plugin(session, calls)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/**"])
    resp = _registry(session).resolve("echo://demo/%73ecret", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "unauthorized"
    assert "禁止访问" in resp.data["message"]
    assert calls.read_text(encoding="utf-8").strip().endswith("/secret")


def test_percent_encoded_dotdot_denied_by_canonical_permission(session,
                                                              tmp_path,
                                                              make_token):
    calls = tmp_path / "calls.txt"
    _write_plugin(session, calls)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/public/**"])
    resp = _registry(session).resolve(
        "echo://demo/public/%2e%2e/secret", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "unauthorized"
    assert not calls.exists()


def test_percent_encoded_control_char_rejected(session, make_token):
    _write_plugin(session)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/**"])
    resp = _registry(session).resolve("echo://demo/a%09b", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "malformed"


def test_encoded_path_is_decoded_for_origin_and_authorizer(session, make_token):
    _write_plugin(session)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/**"])
    resp = _registry(session).resolve("echo://demo/ok%20x", token=tok)
    assert resp.ok
    assert resp.data == "value:/ok x"


def test_origin_canonical_path_with_percent_encoding_rejected(
        session, make_token):
    _write_plugin(session)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/**"])
    resp = _registry(session).resolve("echo://demo/reencode", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "malformed"


def test_illegal_canonical_path_rejected_before_auth(session, make_token):
    _write_plugin(session)
    session.get[PluginRegistryComponent]()
    tok = make_token(["echo://demo/**"])
    resp = _registry(session).resolve("echo://demo/bad-canon", token=tok)
    assert not resp.ok
    assert resp.data["code"] == "malformed"


def test_targeted_then_full_load_is_idempotent(session, make_token):
    pid = _write_plugin(session)
    view = session.get[PluginViewComponent]()
    first = activate_plugin(view, pid, session=session)
    assert first.status[pid] == "ok"
    full = load_plugins(view, session=session)
    assert full.status[pid] == "ok"
    tok = make_token(["echo://demo/**"])
    assert _registry(session).resolve("echo://demo/a", token=tok).ok


def test_runner_unknown_origin_rolls_back(session):
    pid = _write_plugin(
        session,
        origins={"demo": "impl.impl:ORIGIN"},
        runners={"echo": {"ref": "impl.impl:RUNNER", "origins": ["ghost"]}},
    )
    registry = session.get[PluginRegistryComponent]()
    assert "未知 origin" in registry.status[pid]
    assert "demo" not in _registry(session).origins
    assert pid not in registry.manifests


def test_origin_cannot_shadow_builtin(session):
    pid = _write_plugin(
        session,
        origins={"content": "impl.impl:ORIGIN"},
        runners={},
    )
    registry = session.get[PluginRegistryComponent]()
    assert "已注册" in registry.status[pid]
    assert _registry(session).origins.owner("content") == "lectora"
    assert pid not in registry.manifests


def test_plugin_origin_lives_only_in_session_registry(session):
    _write_plugin(session)
    session.get[PluginRegistryComponent]()
    assert "demo" in _registry(session).origins
    from lectora.components.resource.component import build_uri_registry

    assert "demo" not in build_uri_registry().origins
