# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""WebView 任务 API：类型 / 表单 / 创建、列表、取消与删除。"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from lectora.components.catalog.component import FormatsComponent
from lectora.components.task.component import TaskComponent
from lectora.core.session import Session
from tests.webview._webview_support import (  # noqa: F401
    _get, _json_any, _json_dict, _post, env,
)

pytestmark = pytest.mark.e2e


def _post_json(srv, path: str, payload: dict, *, token: str):
    return _post(srv, path, token=token,
                 body=json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _write_txt_format(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "exports.json").write_text(json.dumps([
        {"id": "builtin:txt", "description": "纯文本",
         "pipeline": [
             {"module": "builtin:txt-render",
              "params": {"encoding": "utf-8"}},
             "builtin:export-files"]},
    ], ensure_ascii=False), encoding="utf-8")
    Session.current().get[FormatsComponent]().reset()


class TestTaskApi:
    def test_requires_cookie(self, env):
        srv, _, _ = env
        for path in ("/api/tasks", "/api/task-types"):
            code, _ = _get(srv, path)
            assert code == 401
        code, _ = _post_json(srv, "/api/tasks",
                             {"type": "export", "params": {}}, token="")
        assert code == 401

    def test_types_and_list(self, env):
        srv, lib, _ = env
        code, types = _json_any(srv, "/api/task-types",
                                token=lib._test_token)
        assert code == 200
        ids = {t["id"] for t in types}
        assert {"export", "update"} <= ids

        mgr = Session.current().get[TaskComponent]()
        mgr.create("placeholder", "A/1")
        code, tasks = _json_any(srv, "/api/tasks",
                                token=lib._test_token)
        assert code == 200
        assert any(t["kind"] == "placeholder" and t["key"] == "A/1"
                   for t in tasks)

    def test_export_schema(self, env):
        srv, lib, tmp_path = env
        _write_txt_format(tmp_path)
        code, body = _post_json(srv, "/api/task-types/schema",
                                {"type": "export", "params": {}},
                                token=lib._test_token)
        assert code == 200, body
        schema = json.loads(body.decode("utf-8"))
        by_key = {f["key"]: f for f in schema["fields"]}
        assert by_key["format"]["default"] == "builtin:txt"
        assert by_key["format"]["options"][0]["label"].startswith("builtin:txt")
        assert "encoding" in by_key

    def test_create_export_task(self, env, monkeypatch):
        srv, lib, tmp_path = env
        _write_txt_format(tmp_path)
        import lectora.components.pipeline.export as PE

        monkeypatch.setattr(PE, "export_task", lambda *a, **k: [])
        code, body = _post_json(srv, "/api/tasks", {
            "type": "export",
            "params": {"targets": [{"path": "test", "kind": "md"}],
                       "format": "builtin:txt", "encoding": "utf-8"},
        }, token=lib._test_token)
        assert code == 200, body
        out = json.loads(body.decode("utf-8"))
        assert out["type"] == "export" and len(out["tasks"]) == 1
        ref = out["tasks"][0]
        assert ref["kind"] == "export"
        code, tasks = _json_any(srv, "/api/tasks", token=lib._test_token)
        assert code == 200
        assert any(t["key"] == ref["key"] for t in tasks)

    def test_create_invalid_export_is_400(self, env):
        srv, lib, tmp_path = env
        _write_txt_format(tmp_path)
        code, body = _post_json(srv, "/api/tasks", {
            "type": "export",
            "params": {"targets": [], "format": "builtin:txt"},
        }, token=lib._test_token)
        assert code == 400
        assert "目标" in body.decode("utf-8") or "内容" in body.decode("utf-8")

    def test_missing_type_is_400(self, env):
        srv, lib, _ = env
        code, _ = _post_json(srv, "/api/tasks", {"params": {}},
                             token=lib._test_token)
        assert code == 400

    def test_non_dict_body_400(self, env):
        srv, lib, _ = env
        code, _ = _post(srv, "/api/tasks", body=b'["a"]',
                        token=lib._test_token)
        assert code == 400

    def test_old_export_route_removed(self, env):
        srv, lib, _ = env
        code, _ = _post_json(srv, "/api/export", {}, token=lib._test_token)
        assert code == 404

    def test_cancel_and_delete(self, env):
        srv, lib, _ = env
        mgr = Session.current().get[TaskComponent]()
        pending = mgr.create("demo", "p1")
        code, _ = _post_json(srv, "/api/tasks/cancel",
                             {"kind": "demo", "key": "p1"},
                             token=lib._test_token)
        assert code == 200
        assert pending.snapshot["state"] == "cancelled"

        done = mgr.create("demo", "p2")
        p = done.product_dir() / "a.txt"
        p.write_text("x", encoding="utf-8")
        done.add_file("a.txt", p)
        mgr.finish(done)
        code, body = _post_json(srv, "/api/tasks/delete",
                                {"kind": "demo", "key": "p2"},
                                token=lib._test_token)
        assert code == 200
        assert json.loads(body.decode("utf-8"))["deleted"] is True
        assert mgr.get("demo", "p2") is None
        assert not p.exists()
        code, _ = _get(srv, "/api/task?kind=demo&key=p2",
                       token=lib._test_token)
        assert code == 404

    def test_update_requires_its_permission(self, env):
        srv, lib, _ = env
        code, _ = _post_json(srv, "/api/task-types/schema",
                             {"type": "update", "params": {}},
                             token=lib._test_token)
        assert code == 401
        code, _ = _post_json(srv, "/api/tasks",
                             {"type": "update", "params": {}},
                             token=lib._test_token)
        assert code == 401

    def test_update_schema_and_noop_create(self, env, make_token):
        srv, _, _ = env
        token = str(make_token([
            "get://task/types**", "get://task/type/update/schema**",
            "get://task/create/update**",
        ], note="update-test"))
        code, body = _post_json(srv, "/api/task-types/schema",
                                {"type": "update", "params": {}},
                                token=token)
        assert code == 200, body
        schema = json.loads(body.decode("utf-8"))
        selection = next(f for f in schema["fields"]
                         if f["key"] == "selection")
        assert selection["kind"] == "multiselect"
        assert all("group" in opt for opt in selection["options"])
        code, body = _post_json(srv, "/api/tasks",
                                {"type": "update", "params": {}},
                                token=token)
        assert code == 200, body
        out = json.loads(body.decode("utf-8"))
        assert out["type"] == "update" and out["tasks"] == []
        assert "没有需要更新" in out.get("message", "")
