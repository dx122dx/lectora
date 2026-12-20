# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置任务类型（导出 / 数据源更新）：schema 与创建。"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from lectora.components.pipeline import task_types as TT
from lectora.components.task import TaskTypeError
from lectora.components.task.component import TaskComponent
from lectora.core.session import Session


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def export_env(tmp_path, app_env):
    _write_json(tmp_path / "data" / "exports.json", [
        {"id": "builtin:txt", "description": "纯文本",
         "pipeline": [
             {"module": "builtin:txt-render",
              "params": {"encoding": "utf-8"}},
             "builtin:export-files"]},
    ])
    app_env(tasks=tmp_path / "tasks", data=tmp_path / "data")
    return tmp_path


class TestExportType:
    def test_schema_fields_and_defaults(self, export_env, cli_token):
        schema = TT.ExportTaskType().schema({}, token=cli_token)
        by_key = {f["key"]: f for f in schema["fields"]}
        assert by_key["targets"]["kind"] == "content_targets"
        assert by_key["format"]["kind"] == "select"
        assert by_key["format"].get("default") == "builtin:txt"
        assert by_key["format"].get("refresh") is True
        assert (by_key["format"].get("options") or [])[0]["value"] == "builtin:txt"
        assert by_key["name"]["kind"] == "text"
        assert "encoding" in by_key

    def test_schema_unknown_format(self, export_env, cli_token):
        with pytest.raises(TaskTypeError) as e:
            TT.ExportTaskType().schema({"format": "nope"}, token=cli_token)
        assert e.value.code == "not_found"

    def test_create_validation(self, export_env, cli_token):
        tt = TT.ExportTaskType()
        with pytest.raises(TaskTypeError) as e:
            tt.create({"format": "builtin:txt", "targets": []},
                      token=cli_token)
        assert "目标" in str(e.value) or "内容" in str(e.value)
        with pytest.raises(TaskTypeError):
            tt.create({"format": "builtin:txt",
                       "targets": [{"path": "../x", "kind": "md"}]},
                      token=cli_token)
        with pytest.raises(TaskTypeError) as e:
            tt.create({"format": "nope",
                       "targets": [{"path": "a", "kind": "md"}]},
                      token=cli_token)
        assert e.value.code == "not_found"

    def test_create_submits_task(self, export_env, cli_token, monkeypatch):
        seen: dict = {}

        def fake_export(task, lib, targets, fmt, options, *, name="",
                        token=None, fmt_override=None):
            seen.update(targets=targets, fmt=fmt, options=options,
                        name=name, fmt_override=fmt_override)
            return []

        monkeypatch.setattr("lectora.components.pipeline.export.export_task",
                            fake_export)
        out = TT.ExportTaskType().create(
            {"targets": [{"path": "a", "kind": "md"}],
             "format": "builtin:txt", "encoding": "gb18030",
             "name": "书"}, token=cli_token)
        assert out["type"] == "export" and len(out["tasks"]) == 1
        ref = out["tasks"][0]
        assert ref["kind"] == "export"
        task = Session.current().get[TaskComponent]().get("export",
                                                          ref["key"])
        assert task is not None
        assert task.wait(2)["state"] == "done"
        assert seen["fmt"] == "builtin:txt"
        assert seen["options"]["encoding"] == "gb18030"
        assert seen["targets"] == [{"path": "a", "kind": "md"}]
        assert seen["name"] == "书"


@pytest.fixture
def source_env(tmp_path, app_env):
    _write_json(tmp_path / "data" / "sources.json", [
        {"id": "demo", "name": "演示源", "description": "说明",
         "path": "demo", "tags": ["builtin:default"]},
    ])
    app_env(tasks=tmp_path / "tasks", data=tmp_path / "data")
    return tmp_path


class TestUpdateType:
    def test_schema_lists_sources(self, source_env, cli_token):
        schema = TT.UpdateTaskType().schema({}, token=cli_token)
        by_key = {f["key"]: f for f in schema["fields"]}
        assert "names" not in by_key and "tags" not in by_key
        sel = by_key["selection"]
        assert sel["kind"] == "multiselect"
        assert sel.get("options") == [
            {"value": "tag:builtin:default",
             "label": "标签 · builtin:default", "group": "按标签"},
            {"value": "source:builtin:demo",
             "label": "演示源 (builtin:demo)", "group": "按数据源"},
        ]
        assert by_key["jobs"].get("default") == 2
        assert by_key["override"]["kind"] == "text_list"

    def test_create_missing_source(self, source_env, cli_token):
        with pytest.raises(TaskTypeError) as e:
            TT.UpdateTaskType().create({"selection": ["source:nope"]},
                                       token=cli_token)
        assert e.value.code == "not_found"

    def test_create_unknown_selection_token(self, source_env, cli_token):
        with pytest.raises(TaskTypeError):
            TT.UpdateTaskType().create({"selection": ["bogus:x"]},
                                       token=cli_token)

    def test_create_no_candidates_is_noop(self, source_env, cli_token):
        # 这里选不存在的标签无命中；按标签筛选同样走 CLI 同一套规则
        out = TT.UpdateTaskType().create(
            {"selection": ["tag:builtin:weekly"]}, token=cli_token)
        assert out["tasks"] == [] and "没有需要更新" in out.get("message", "")

    def test_create_starts_source_tasks(self, source_env, cli_token,
                                        monkeypatch):
        seen = {}

        def fake_download(spec, vfs, *, task=None, lock_dir=None,
                          modules=None, parent_token=None, jobs=0):
            seen.update(spec=spec, task=task, jobs=jobs)
            return 1, 2

        monkeypatch.setattr(
            "lectora.components.pipeline.source_update.download_source",
            fake_download)
        out = TT.UpdateTaskType().create(
            {"selection": ["source:builtin:demo"], "jobs": 1},
            token=cli_token)
        assert out["type"] == "update" and len(out["tasks"]) == 1
        ref = out["tasks"][0]
        assert ref["kind"] == "source"
        task = Session.current().get[TaskComponent]().get("source",
                                                          ref["key"])
        assert task is not None
        state = "pending"
        for _ in range(100):
            snap = task.snapshot
            state = snap["state"]
            if state not in ("pending", "running"):
                break
            time.sleep(0.02)
        assert state == "done", task.snapshot
        assert seen["spec"]["id"] == "builtin:demo"
        assert seen["jobs"] == 1
        lock = source_env / "data" / "lock" / "sources-lock.json"
        for _ in range(100):
            if lock.is_file():
                break
            time.sleep(0.02)
        assert lock.is_file()

    def test_blocking_update_sources_shared(self, source_env, cli_token,
                                             monkeypatch):
        from lectora.components.content.component import LibraryComponent
        from lectora.components.pipeline.source_update import update_sources

        def fake_download(spec, vfs, *, task=None, lock_dir=None,
                          modules=None, parent_token=None, jobs=0):
            return 2, 3

        monkeypatch.setattr(
            "lectora.components.pipeline.source_update.download_source",
            fake_download)
        env = Session.current()
        vfs = env.get[LibraryComponent]().vfs
        results = update_sources(
            [{"id": "builtin:demo", "_bare_name": "demo", "path": "demo",
              "_version": 1}],
            vfs, jobs=1, parent_token=cli_token)
        assert results["builtin:demo"] == (2, 3, None)
        assert (source_env / "data" / "lock" / "sources-lock.json").is_file()
        assert vfs.exist("demo")
