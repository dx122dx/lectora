# -*- coding: utf-8 -*-
"""WebView JSON API：树 / 节点 / 章节 / 搜索 / 格式 / 任务 / 导出面板。"""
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
from lectora.components.security import SecurityComponent
from lectora.components.task.manager import TaskComponent

pytestmark = pytest.mark.e2e




# --------------------------------------------------------------------------- #
# /api/tree
# --------------------------------------------------------------------------- #

class TestApiTree:
    def test_no_cookie_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/tree")
        assert code == 401

    def test_bad_token_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/tree", token="not-a-real-token")
        assert code == 401

    def test_tree(self, env):
        srv, lib, _ = env
        code, lines = _ndjson(srv, "/api/tree", token=lib._test_token)
        assert code == 200
        assert "root" in lines[0] and "total" in lines[0]
        assert lines[-1] == {"done": True}
        assert any(x.get("path") == "test" for x in lines[1:-1])


# --------------------------------------------------------------------------- #
# /api/node
# --------------------------------------------------------------------------- #

class TestApiNode:
    def test_no_cookie_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/node?path=")
        assert code == 401

    def test_bad_token_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/node?path=",
                            token="not-a-real-token")
        assert code == 401

    def test_root(self, env):
        srv, lib, _ = env
        code, lines = _ndjson(srv, "/api/node?path=", token=lib._test_token)
        assert code == 200
        assert lines[0]["total"] >= 1
        assert lines[-1] == {"done": True}
        assert any(x.get("path") == "test" for x in lines[1:-1])

    def test_traversal_blocked(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/node?path=..%2Fetc")
        assert code == 403

    def test_missing_path_400(self, env):
        """缺 path 参数（≠ 空值）→ 400。"""
        srv, lib, _ = env
        for url in ("/api/node", "/api/node?children=nosuch"):
            code, _ = _json_any(srv, url, token=lib._test_token)
            assert code == 400, url


# --------------------------------------------------------------------------- #
# /api/chapter
# --------------------------------------------------------------------------- #

class TestApiChapter:
    def test_no_cookie_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/chapter?path=test")
        assert code == 401

    def test_bad_token_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/chapter?path=test",
                            token="not-a-real-token")
        assert code == 401

    def test_chapter(self, env):
        srv, lib, _ = env
        code, data = _json_dict(srv, "/api/chapter?path=test",
                                token=lib._test_token)
        assert code == 200
        assert data["title"] == "测试章节"
        assert data["author"] == "李四"

    def test_missing(self, env):
        srv, lib, _ = env
        code, _ = _json_any(srv, "/api/chapter?path=nosuch",
                            token=lib._test_token)
        assert code == 404

    def test_traversal_blocked(self, env):
        srv, lib, _ = env
        code, _ = _json_any(srv, "/api/chapter?path=..%2Fetc",
                            token=lib._test_token)
        assert code == 403

    def test_missing_path_400(self, env):
        """缺 path 参数（≠ 空值）→ 400：错参数名不再被悄悄当成根目录。"""
        srv, lib, _ = env
        for url in ("/api/chapter", "/api/chapter?children=nosuch"):
            code, _ = _json_any(srv, url, token=lib._test_token)
            assert code == 400, url

    def test_dir_page_root(self, env):
        """目录页：允许空 path（根目录），并回 description / is_dir。"""
        srv, lib, _ = env
        code, data = _json_dict(srv, "/api/chapter?path=",
                                token=lib._test_token)
        assert code == 200
        assert data["is_dir"] is True
        assert data["title"] == "根"
        assert data["description"] == "根目录说明"

    def test_has_description_key(self, env):
        srv, lib, _ = env
        code, data = _json_dict(srv, "/api/chapter?path=test",
                                token=lib._test_token)
        assert code == 200
        assert data["description"] == ""


# --------------------------------------------------------------------------- #
# /api/search
# --------------------------------------------------------------------------- #

class TestApiSearch:
    def test_no_cookie_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/search?q=")
        assert code == 401

    def test_bad_token_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/search?q=",
                            token="not-a-real-token")
        assert code == 401

    def test_search(self, env):
        srv, lib, _ = env
        q = quote("测试")
        code, lines = _ndjson(srv, f"/api/search?q={q}",
                              token=lib._test_token)
        assert code == 200
        assert lines[0] == {"total": None}
        assert lines[-2]["total"] >= 1
        assert lines[-1] == {"done": True}

    def test_search_empty(self, env):
        srv, lib, _ = env
        code, lines = _ndjson(srv, "/api/search?q=", token=lib._test_token)
        assert code == 200
        assert lines == [{"total": 0}, {"done": True}]


# --------------------------------------------------------------------------- #
# /api/formats
# --------------------------------------------------------------------------- #

class TestApiFormats:
    def test_no_cookie_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/formats")
        assert code == 401

    def test_bad_token_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/formats", token="not-a-real-token")
        assert code == 401

    def test_formats(self, env):
        srv, lib, _ = env
        # 顶层是 list（格式定义数组）
        code, data = _json_any(srv, "/api/formats", token=lib._test_token)
        assert code == 200
        assert isinstance(data, list)

    @staticmethod
    def _write_formats(root: Path, items: list) -> None:
        data = root / "data"
        data.mkdir(parents=True, exist_ok=True)
        (data / "exports.json").write_text(
            json.dumps(items, ensure_ascii=False), encoding="utf-8")

    def test_fields_and_defaults(self, env, tmp_path):
        """能力视图：fields 只含该格式 pipeline 各模块的 user_params。"""
        srv, lib, _ = env
        self._write_formats(tmp_path, [
            {"id": "txt", "description": "纯文本",
             "pipeline": [{"module": "txt-render",
                           "params": {"encoding": "utf-8"}},
                          "export-files"]},
            {"id": "docx", "description": "单栏",
             "pipeline": [{"module": "docx-render",
                           "params": {"font": "宋体 (SimSun)",
                                      "size_pt": 12}},
                          "export-files"]},
            {"id": "epub", "description": "电子书",
             "pipeline": ["epub-render", "export-files"]},
        ])
        Session.current().reload()
        code, data = _json_any(srv, "/api/formats", token=lib._test_token)
        assert code == 200
        # 按描述取（格式名与描述都在契约里；名字的归一在 config 层另测）
        by = {f["description"]: f for f in data}
        assert set(by) == {"纯文本", "单栏", "电子书"}

        txt = by["纯文本"]
        assert [x["key"] for x in txt["fields"]] == ["encoding"]
        assert "pipeline" not in txt            # 出口契约只给能力视图
        assert txt["defaults"] == {"encoding": "utf-8"}
        enc = txt["fields"][0]
        assert enc["type"] == "string"
        assert "gbk" in enc["examples"]         # 建议值
        assert "enum" not in enc                # 不是闭合枚举
        assert enc["default"] == "utf-8"

        docx = by["单栏"]
        keys = [x["key"] for x in docx["fields"]]
        # 声明顺序 + 未在格式 params 里出现的能力（columns 等）也在
        assert keys[:4] == ["font", "size_pt", "line_height", "columns"]
        assert docx["fields"][1]["default"] == 12
        assert docx["defaults"]["font"] == "宋体 (SimSun)"

        epub = by["电子书"]
        # epub 只支持预热图片：不出字体 / 页面 / 编码等无关键
        assert [x["key"] for x in epub["fields"]] == ["warm_images"]

    def test_field_examples_from_declared_uri(self, env, tmp_path, monkeypatch):
        """font 的候选值来自 schema 声明的内部 URI（本机字体清单）。"""
        from lectora.components.resource import fonts
        monkeypatch.setattr(fonts, "local_fonts", lambda **kw: [
            {"family": "宋体", "path": "C:/f/simsun.ttc", "index": 0,
             "cjk": True},
            {"family": "SimSun", "path": "C:/f/simsun.ttc", "index": 0,
             "cjk": True},
            {"family": "宋体", "path": "C:/f/simsun.ttc", "index": 1,
             "cjk": True}])
        srv, lib, _ = env
        self._write_formats(tmp_path, [
            {"id": "docx", "description": "单栏",
             "pipeline": [{"module": "docx-render", "params": {}},
                          "export-files"]}])
        Session.current().reload()
        code, data = _json_any(srv, "/api/formats", token=lib._test_token)
        assert code == 200
        font = next(x for x in data[0]["fields"] if x["key"] == "font")
        assert font["examples"] == ["宋体", "SimSun"]     # 去重、保持扫描序

    def test_examples_from_denied_is_empty(self, env, tmp_path, root_token):
        """来源读不到（权限窄）→ examples 为空，格式表仍可用。"""
        srv, lib, _ = env
        self._write_formats(tmp_path, [
            {"id": "docx", "description": "单栏",
             "pipeline": [{"module": "docx-render", "params": {}},
                          "export-files"]}])
        Session.current().reload()
        narrow = str(Session.current().get[SecurityComponent]().derive(
            root_token, ["get://config/**", "get://contribution/all/**"],
            note="no-fonts"))
        code, data = _json_any(srv, "/api/formats", token=narrow)
        assert code == 200
        font = next(x for x in data[0]["fields"] if x["key"] == "font")
        assert font.get("examples", []) == []

    def test_fields_survive_module_denied(self, env, tmp_path, root_token):
        """模块能力读不到（权限窄）时降级：格式表仍可用，只是 fields 为空。"""
        srv, lib, _ = env
        self._write_formats(tmp_path, [
            {"id": "txt", "pipeline": ["txt-render", "export-files"]}])
        Session.current().reload()
        narrow = str(Session.current().get[SecurityComponent]().derive(
            root_token, ["get://config/**"], note="narrow"))
        code, data = _json_any(srv, "/api/formats", token=narrow)
        assert code == 200
        assert len(data) == 1
        assert data[0]["fields"] == []


# --------------------------------------------------------------------------- #
# /api/task
# --------------------------------------------------------------------------- #

class TestApiTask:
    def test_missing_params_400(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/task")
        assert code == 400

    def test_no_cookie_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/task?kind=placeholder&key=no-such")
        assert code == 401

    def test_unknown_task_404(self, env):
        srv, lib, _ = env
        code, _ = _json_any(srv, "/api/task?kind=placeholder&key=no-such",
                            token=lib._test_token)
        assert code == 404

    def test_placeholder_snapshot(self, env):
        
        srv, lib, _ = env
        Session.current().get[TaskComponent]().create("placeholder", "A/1")
        code, data = _json_dict(
            srv, "/api/task?kind=placeholder&key=A%2F1",
            token=lib._test_token)
        assert code == 200
        assert data["state"] == "pending"
        assert data["key"] == "A/1"


# --------------------------------------------------------------------------- #
# /api/count
# --------------------------------------------------------------------------- #

class TestApiCount:
    def test_empty(self, env):
        srv, _, _ = env
        code, data = _json_dict(srv, "/api/count")
        assert code == 200
        assert data == {"counts": {}}

    def test_no_cookie_401(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/count?paths=test")
        assert code == 401

    def test_root_blank_path(self, env):
        """空 paths 值 = 根目录（勾选根目录时要能数出整库篇数）。"""
        srv, lib, _ = env
        code, data = _json_dict(srv, "/api/count?paths=",
                                token=lib._test_token)
        assert code == 200
        assert data["counts"][""] == 1        # content/ 下只有 test.md 一章

    def test_with_token(self, env):
        srv, lib, _ = env
        code, data = _json_dict(srv, "/api/count?paths=test",
                                token=lib._test_token)
        assert code == 200
        assert "counts" in data


# --------------------------------------------------------------------------- #
# /api/internal
# --------------------------------------------------------------------------- #

class TestApiInternal:
    def test_missing_uri(self, env):
        srv, _, _ = env
        code, _ = _json_any(srv, "/api/internal")
        assert code == 400

    def test_no_cookie_401(self, env):
        """无 cookie → 401。"""
        srv, _, _ = env
        code, _ = _json_any(
            srv, "/api/internal?uri=get%3A%2F%2Fassets%2Fcache%2Fno.png")
        assert code == 401

    def test_bad_token_401(self, env):
        """cookie 里的 token 未登记 → 401。"""
        srv, _, _ = env
        code, _ = _get(
            srv,
            "/api/internal?uri=get%3A%2F%2Fassets%2Fcache%2Fno.png",
            token="not-a-real-token",
        )
        assert code == 401

    def test_unavailable(self, env):
        srv, lib, _ = env
        code, _ = _get(
            srv,
            "/api/internal?uri=get%3A%2F%2Fassets%2Fcache%2Fno.png",
            token=lib._test_token,
        )
        assert code == 404

    def test_external_blocked_before_auth(self, env):
        """external origin 在 cookie 校验之前就被拒。"""
        srv, _, _ = env
        code, _ = _json_any(
            srv,
            "/api/internal?uri=get%3A%2F%2Fexternal%2Fhttp%253A%252F%252Fx%252F")
        assert code == 403

    def test_http_runner_blocked_before_auth(self, env):
        """`http://assets/...` 的 origin_type 恰好通过白名单，但 http(s)
        会短路到下载队列（绕过 registry 鉴权）→ 必须在 HTTP 边界拒掉。"""
        srv, _, _ = env
        code, _ = _json_any(
            srv, "/api/internal?uri=" + quote("http://assets/x.png"))
        assert code == 403


class TestApiExportBody:
    def test_non_dict_body_400(self, env):
        """JSON 合法但不是对象 → 400，而不是 AttributeError → 500。"""
        srv, _, _ = env
        code, _ = _post(srv, "/api/export", body=b'["a"]')
        assert code == 400

    def test_empty_targets_400(self, env):
        srv, _, _ = env
        code, _ = _post(srv, "/api/export", body=b'{"targets": []}')
        assert code == 400

    def test_cached_file(self, env):
        srv, lib, _ = env
        p = lib.asset_store.cache_dir / "test.png"
        p.write_bytes(PNG)
        code, body = _get(
            srv,
            "/api/internal?uri=get%3A%2F%2Fassets%2Fcache%2Ftest.png",
            token=lib._test_token,
        )
        assert code == 200
        assert body == PNG
