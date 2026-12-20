# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""WebView 导出：任务产物下载与目录导出。"""
from __future__ import annotations

import json
import threading
import time
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from tests.support import make_config, make_library
from lectora.components.content.library import Library
from lectora.core.session import Session
from lectora.components.config import AppConfig
from lectora.webview.assets import _collect_internal_uris
from lectora.webview.http_util import _json_safe
from lectora.webview.server import ExportServer
from lectora.webview.static_assets import _STATIC_DIR

from tests.webview._webview_support import (  # noqa: F401
    PNG, _auth_body, _cfg_with_groups, _concurrent_posts, _cookie_token,
    _get, _head, _json_any, _json_dict, _ndjson, _patch_ask, _patch_confirm,
    _post, _post_headers, env,
)
from lectora.components.task.component import TaskComponent

pytestmark = pytest.mark.e2e




# --------------------------------------------------------------------------- #
# /tasks
# --------------------------------------------------------------------------- #

class TestExports:
    def test_no_cookie_401(self, env):
        srv, _, _ = env
        code, _ = _get(srv, "/tasks/export/nosuchtask/x.txt")
        assert code == 401

    def test_bad_name_403(self, env):
        """缺 tid 的旧式路径 → 403（不再按文件名直接读盘）。"""
        srv, lib, _ = env
        code, _ = _get(srv, "/tasks/export/nope.txt", token=lib._test_token)
        assert code == 403

    def test_missing(self, env):
        """任务不存在 → 404。"""
        srv, lib, _ = env
        code, _ = _get(srv, "/tasks/export/nosuchtask/x.txt",
                       token=lib._test_token)
        assert code == 404

    def test_cjk_punctuation_name_not_403(self, env):
        """产物名里的 ·（）等标点不得被判成非法文件名（自动命名会带它们）。"""
        srv, lib, _ = env
        name = quote("临高·本地（33 篇） 第一卷·第一卷 选定.txt")
        code, _ = _get(srv, f"/tasks/export/nosuchtask/{name}",
                       token=lib._test_token)
        assert code == 404          # 通关文件名校验 → 任务不存在

    def test_download_ok(self, env):
        """产物下载 200：Content-Length 与实际字节一致（流式分块写出）。"""
        
        srv, lib, _ = env
        blob = b"PK\x03\x04" + bytes(range(256)) * 400      # ~100KB，跨多块
        tid = "task-dl"
        mgr = Session.current().get[TaskComponent]()
        task = mgr.create("export", tid)
        p = task.product_dir() / "out.epub"
        p.write_bytes(blob)
        task.add_file("out.epub", p)
        mgr.finish(task)

        host, port = srv.server_address[:2]
        req = Request(f"http://{host}:{port}/tasks/export/{tid}/out.epub",
                      headers={"Cookie": f"lgqm_token={lib._test_token}"})
        with urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            assert int(resp.headers["Content-Length"]) == len(blob)
            assert "attachment" in resp.headers["Content-Disposition"]
            assert resp.read() == blob

    def test_download_survives_manager_restart(self, env):
        """任务元数据落盘：进程重启后仍能查询并下载已完成产物。"""
        srv, lib, _ = env
        tid = "task-restart"
        sess = Session.current()
        mgr = sess.get[TaskComponent]()
        task = mgr.create("export", tid, web=True)
        p = task.product_dir() / "out.txt"
        p.write_bytes(b"hello")
        task.add_file("out.txt", p)
        mgr.finish(task)

        # 模拟进程重启：丢掉内存表，从索引重建
        sess._resources.pop(TaskComponent, None)
        sess._components.pop(TaskComponent, None)
        restored = sess.get[TaskComponent]().get("export", tid)
        assert restored is not None
        assert restored.snapshot["state"] == "done"

        code, body = _get(srv, f"/tasks/export/{tid}/out.txt",
                           token=lib._test_token)
        assert code == 200
        assert body == b"hello"
