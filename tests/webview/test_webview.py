# -*- coding: utf-8 -*-
"""WebView 服务器单元测试：起真实 HTTP server（随机端口），用 urllib 打端点。"""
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

pytestmark = pytest.mark.e2e

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _get(srv, path: str, *, token: str = ""):
    host, port = srv.server_address[:2]
    url = f"http://{host}:{port}{path}"
    headers = {}
    if token:
        headers["Cookie"] = f"lgqm_token={token}"
    req = Request(url, headers=headers)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except HTTPError as e:
        return e.code, e.read()


def _post(srv, path: str, *, token: str = "", body: bytes = b""):
    host, port = srv.server_address[:2]
    url = f"http://{host}:{port}{path}"
    headers = {}
    if token:
        headers["Cookie"] = f"lgqm_token={token}"
    req = Request(url, headers=headers, method="POST", data=body)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except HTTPError as e:
        return e.code, e.read()


def _post_headers(srv, path: str, *, token: str = "",
                  body: bytes = b"") -> tuple[int, Any]:
    """POST 并返回 ``(status, headers)``（断言 Set-Cookie 用）。"""
    host, port = srv.server_address[:2]
    headers = {"Cookie": f"lgqm_token={token}"} if token else {}
    req = Request(f"http://{host}:{port}{path}", method="POST", data=body,
                  headers=headers)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers
    except HTTPError as e:
        return e.code, e.headers


def _head(srv, path: str, *, token: str = ""):
    """HEAD 请求 → ``(status, headers, body)``。"""
    host, port = srv.server_address[:2]
    headers = {"Cookie": f"lgqm_token={token}"} if token else {}
    req = Request(f"http://{host}:{port}{path}", method="HEAD", headers=headers)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except HTTPError as e:
        return e.code, dict(e.headers), e.read()


def _cookie_token(set_cookie: str) -> str:
    """从 Set-Cookie 里取 ``lgqm_token`` 的值；没有 → ""。

    用 ``http.cookies.SimpleCookie`` 解析（服务端已改用同一套标准库）：
    值可能带引号（token 含 ``/``），取 ``morsel.value`` 即去引号后的原文。
    """
    jar = SimpleCookie()
    jar.load(set_cookie or "")
    morsel = jar.get("lgqm_token")
    return morsel.value if morsel is not None else ""


def _cfg_with_groups(tmp_path, groups, *, asking_code=None):
    """把 ``server.auth.groups``（可选 ``asking-code``）写进 config.json。"""
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    auth: dict = {"groups": groups}
    if asking_code is not None:
        auth["asking-code"] = asking_code
    (data / "config.json").write_text(
        json.dumps({"server": {"auth": auth}}, ensure_ascii=False),
        encoding="utf-8")
    return make_config(root=tmp_path)


def _json_any(srv, path: str, *, token: str = "") -> tuple[int, Any]:
    """GET 并解析任意 JSON；解析失败即测试 fail。"""
    code, body = _get(srv, path, token=token)
    try:
        return code, json.loads(body.decode("utf-8"))
    except Exception:
        pytest.fail(f"_json_any 解析失败 {path}: {body[:200]!r}")


def _json_dict(srv, path: str, *, token: str = "") -> tuple[int, dict]:
    """GET 并解析为 dict；顶层非 dict 即测试 fail。"""
    code, data = _json_any(srv, path, token=token)
    assert isinstance(data, dict), \
        f"_json_dict 顶层非 dict {path}: {type(data).__name__}"
    return code, data


def _ndjson(srv, path: str, *, token: str = "") -> tuple[int, list]:
    """GET 流式端点并解析 NDJSON：返回 ``(status, [每行 dict])``。"""
    code, body = _get(srv, path, token=token)
    lines: list = []
    if code == 200:
        try:
            lines = [json.loads(x)
                     for x in body.decode("utf-8").splitlines() if x]
        except Exception:
            pytest.fail(f"_ndjson 解析失败 {path}: {body[:200]!r}")
    return code, lines


def _patch_ask(monkeypatch, *, answer: bool, delay: float = 0.0) -> dict:
    """把授权模块里的 ``ask_code`` 换成计数器版（可加延迟，便于并发压测）。"""
    import lectora.webview.auth as _auth

    calls: dict = {"n": 0, "codes": [], "shown": []}

    def fake(title, lines=None, code="", **kw):
        calls["n"] += 1
        calls["codes"].append(code)
        calls["shown"].append(bool(kw.get("shown", True)))
        if delay:
            time.sleep(delay)
        return answer

    monkeypatch.setattr(_auth, "ask_code", fake)
    return calls


def _patch_confirm(monkeypatch, *, answer: bool) -> dict:
    """把授权模块里的 ``ask_confirm`` 换成计数器版（核对码位数 = 0 的 y/N 路径）。"""
    import lectora.webview.auth as _auth

    calls = {"n": 0}

    def fake(title, lines=None):
        calls["n"] += 1
        return answer

    monkeypatch.setattr(_auth, "ask_confirm", fake)
    return calls


def _auth_body(groups=None, *, code: str = "123456",
               client: str = "test-client") -> bytes:
    """构造 ``/api/auth/request`` 请求体（6 位人工核对码 + 客户端标识）。"""
    body: dict = {"code": code, "client_id": client}
    if groups is not None:
        body["groups"] = groups
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def _concurrent_posts(srv, n: int, body: bytes) -> list:
    """并发发 n 个授权申请，返回各自的状态码（按发起顺序）。"""
    out: list = [None] * n

    def worker(i: int) -> None:
        try:
            out[i] = _post(srv, "/api/auth/request", body=body)[0]
        except Exception as e:  # noqa: BLE001
            out[i] = repr(e)

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=15)
    return out


@pytest.fixture
def env(tmp_path, app_env, root_token):
    content = tmp_path / "content"
    content.mkdir()
    (content / "_index.md").write_text(
        "---\ntitle: 根\ndescription: 根目录说明\ntype: volume\n---\n",
        encoding="utf-8")
    (content / "test.md").write_text(
        "---\ntitle: 测试章节\nauthor: 李四\n---\n正文\n",
        encoding="utf-8")

    config = make_config(root=tmp_path)
    lib = make_library(config)

    # 供测试使用的浏览器会话 token（模拟 cookie）：由 ROOT 派生
    from lectora.components.security import DEFAULT_PERMISSIONS
    setattr(lib, "_test_token", str(Session.current().security.derive(
        root_token, DEFAULT_PERMISSIONS, note="test",
    )))
    # 真实签发的浏览器 token：默认权限 + required 组（manage）——
    # `_AuthGate._mint` 就是这么拼的；`_test_token` 只用于"缺 @self"的负例。
    from lectora.components.config import DEFAULT_AUTH_GROUPS
    _required = [p for spec in DEFAULT_AUTH_GROUPS.values()
                 if spec.get("type") == "required"
                 for p in spec.get("permission") or []]
    setattr(lib, "_browser_token", str(Session.current().security.derive(
        root_token, tuple(dict.fromkeys(tuple(DEFAULT_PERMISSIONS)
                                       + tuple(_required))),
        note="browser",
    )))
    # 带「授权管理」权限（内置 manage 组）的 token：查看 / 撤销自身
    setattr(lib, "_manage_token", str(Session.current().security.derive(
        root_token, ["get://security/tokens/*/@self"],
        prefix="manage", note="manage")))

    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()

    # core 层环境（含 assets / lib / config）：HTTP 请求跑在别的线程，
    # 靠进程级回退可见
    app_env(assets=lib.assets_dir, content=content, data=tmp_path / "data",
            tasks=tasks_dir, lib=lib, config=config)

    # 浏览器 token 的签发父身份 = 管理身份（与生产 serve 一致）
    from lectora.components.resource.permissions import CLI_PERMISSIONS
    from lectora.components.security import TokenKind
    parent = Session.current().security.derive(
        root_token, CLI_PERMISSIONS, kind=TokenKind.RUNTIME,
        prefix="cli", note="test-cli")
    srv = ExportServer(("127.0.0.1", 0), lib, tasks_dir, parent_token=parent)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv, lib, tmp_path
    srv.shutdown()
    srv.server_close()


# --------------------------------------------------------------------------- #
# 辅助函数
# --------------------------------------------------------------------------- #

class TestHelpers:
    def test_json_safe_primitive(self):
        assert _json_safe(1) == 1
        assert _json_safe("a") == "a"
        assert _json_safe(None) is None

    def test_json_safe_dict(self):
        assert _json_safe({"a": 1}) == {"a": 1}

    def test_json_safe_path(self):
        # Path.__str__ 是平台相关的（Windows 用 \）；比较字符串化结果
        p = Path("a") / "b"
        assert _json_safe(p) == str(p)

    def test_collect_internal_uris_empty(self):
        assert _collect_internal_uris("") == []
        assert _collect_internal_uris("<p>no img</p>") == []

    def test_collect_internal_uris_one(self):
        html = ('<img src="/api/internal?uri='
                'get%3A%2F%2Fassets%2Ffoo">')
        assert _collect_internal_uris(html) == ["get://assets/foo"]

    def test_collect_internal_uris_multiple(self):
        html = ('<img src="/api/internal?uri=a%3A%2F%2Fb">'
                '<img src="/api/internal?uri=c%3A%2F%2Fd">')
        assert _collect_internal_uris(html) == ["a://b", "c://d"]


# --------------------------------------------------------------------------- #
# /
# --------------------------------------------------------------------------- #

class TestIndex:
    def test_index(self, env):
        srv, _, _ = env
        code, body = _get(srv, "/")
        assert code == 200
        assert len(body) > 0

    def test_static_refs_are_versioned(self, env):
        """静态引用带 ?v=<mtime>：改文件即换 URL，
        避免「旧脚本配新 index.html」这类错配（面板空白的老坑）。"""
        import re as _re
        srv, _, _ = env
        code, body = _get(srv, "/")
        assert code == 200
        html = body.decode("utf-8")
        refs = _re.findall(r"/static/([\w.\-]+)\?v=\d+", html)
        expected = sorted(p.name for p in _STATIC_DIR.iterdir()
                          if p.suffix in (".js", ".css"))
        assert expected, "static 目录里没有 js/css"
        assert sorted(refs) == expected

    def test_versioned_static_serves(self, env):
        """带 ?v= 的静态资源照常可取（query 不进路径解析）。"""
        srv, _, _ = env
        code, body = _get(srv, "/static/00-core.js?v=123")
        assert code == 200
        assert b"function" in body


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
        narrow = str(Session.current().security.derive(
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
        narrow = str(Session.current().security.derive(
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
        Session.current().tasks.create("placeholder", "A/1")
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


# --------------------------------------------------------------------------- #
# 控制台询问版式（授权树状列表）
# --------------------------------------------------------------------------- #

class TestPermissionLines:
    """授权询问打印的说明行：``▸`` 树状列表（rich 标记，供 ask_* 原样打印）。"""

    def test_tree_shape(self, env):
        """一行组名 + 每行一个授权模式（子项缩进 4 空格）。"""
        import lectora.webview.auth as _auth
        from lectora.utils.console import tree_marker
        m = tree_marker()
        lines = _auth._permission_lines(("content",))
        assert lines == [
            "[bold]申请的权限组：[/bold]",
            f"[cyan]{m}[/cyan] [bold]阅读正文与目录[/bold]",
            f"    [cyan]{m}[/cyan] [dim]get://content/**[/dim]",
            f"    [cyan]{m}[/cyan] [dim]library://content/**[/dim]",
            "[dim]未设置过期时间（不会自动续期）。[/dim]",
        ]

    def test_multiple_groups(self, env):
        import lectora.webview.auth as _auth
        from lectora.utils.console import tree_marker
        m = tree_marker()
        lines = _auth._permission_lines(("content", "config"))
        assert lines.count("[bold]申请的权限组：[/bold]") == 1
        assert f"[cyan]{m}[/cyan] [bold]阅读正文与目录[/bold]" in lines
        assert f"[cyan]{m}[/cyan] [bold]读取运行配置（导出格式等）[/bold]" in lines

    def test_empty_picks(self, env):
        import lectora.webview.auth as _auth
        lines = _auth._permission_lines(())
        assert len(lines) == 1
        assert "未指定权限组" in lines[0]

    def test_validity_line_mentions_renewal(self, env):
        """询问里要说清能活多久、会自动续期、最长到哪。"""
        import lectora.webview.auth as _auth
        tail = _auth._permission_lines(("content",), 3600, 2592000)[-1]
        assert "有效期 1 小时" in tail
        assert "自动续期" in tail
        assert "30 天" in tail

    def test_validity_line_without_cap(self, env):
        import lectora.webview.auth as _auth
        tail = _auth._permission_lines(("content",), 600, 0)[-1]
        assert "10 分钟" in tail and "无绝对上限" in tail

    def test_no_expiry_line(self, env):
        import lectora.webview.auth as _auth
        tail = _auth._permission_lines(("content",), 0, 0)[-1]
        assert "未设置过期时间" in tail

    def test_asking_code_length_clamped(self, env, patch_env, tmp_path):
        """绕过配置校验的离谱位数 → 端点只报上限值（前端按位数分配内存）。"""
        import lectora.webview.auth as _auth
        from lectora.components.config import ASKING_CODE_MAX_LEN
        cfg = make_config(root=tmp_path)
        cfg.snapshot.server.auth.asking_code.length = 1145141919810
        patch_env(config=cfg)
        assert _auth._auth_code_len() == ASKING_CODE_MAX_LEN

    def test_label_markup_escaped(self, env, patch_env, tmp_path):
        """组名里的方括号必须转义（否则会破坏标记、打断询问）。"""
        import lectora.webview.auth as _auth
        from lectora.utils.console import tree_marker
        m = tree_marker()
        patch_env(config=_cfg_with_groups(tmp_path, {
            "reader": {"label": "阅读[bold]",
                       "permission": ["get://content/**"],
                       "type": "optional"},
        }))
        lines = _auth._permission_lines(("reader",))
        assert f"[cyan]{m}[/cyan] [bold]阅读\\[bold][/bold]" == lines[1]


# --------------------------------------------------------------------------- #
# /api/auth/covers（权限组可用性：@self 覆盖判定）
# --------------------------------------------------------------------------- #

class TestAuthCovers:
    """前端「✓ / ✗ / — / ?」标记的数据源；鉴权仍全在 resolve 内。"""

    def test_missing_param(self, env):
        srv, lib, _ = env
        code, _ = _json_any(srv, "/api/auth/covers", token=lib._manage_token)
        assert code == 400

    def test_no_cookie_not_covered(self, env):
        srv, _, _ = env
        code, data = _json_dict(
            srv, "/api/auth/covers?permissions=" + quote("get://content/**"))
        assert code == 200
        assert data == {"covered": False}        # 未携带 token → 无覆盖

    def test_manage_token_covers_its_own_permission(self, env):
        srv, lib, _ = env
        code, data = _json_dict(
            srv, "/api/auth/covers?permissions="
            + quote("get://security/tokens/*/@self"), token=lib._manage_token)
        assert code == 200
        assert data["covered"] is True

    def test_manage_token_lacks_content(self, env):
        srv, lib, _ = env
        code, data = _json_dict(
            srv, "/api/auth/covers?permissions=" + quote("get://content/**"),
            token=lib._manage_token)
        assert code == 200
        assert data["covered"] is False

    def test_token_without_manage_is_unauthorized(self, env):
        """没有 @self 权限的 token 不能问覆盖（401，而不是 200+false）。"""
        srv, lib, _ = env
        code, _ = _json_any(
            srv, "/api/auth/covers?permissions=" + quote("get://content/**"),
            token=lib._test_token)
        assert code == 401


class TestApiAuth:
    def test_check_no_cookie(self, env):
        srv, _, _ = env
        code, data = _json_dict(srv, "/api/auth/check")
        assert code == 200
        assert data == {"authed": False}

    def test_check_with_token(self, env):
        """真实签发的 token（含 required 组）→ authed=True。

        探针是 ``query/@self``：它必须落在"每次签发都必然包含"的权限上，
        不能依赖可取消的 default 组（否则用户取消勾选 config 后会反复弹
        授权面板）。
        """
        srv, lib, _ = env
        code, body = _get(srv, "/api/auth/check", token=lib._browser_token)
        assert code == 200
        assert json.loads(body.decode("utf-8")) == {"authed": True}

    def test_check_token_without_self_is_unauthed(self, env):
        """没有 @self 权限的 token（非正常签发路径）→ authed=False。"""
        srv, lib, _ = env
        code, body = _get(srv, "/api/auth/check", token=lib._test_token)
        assert code == 200
        assert json.loads(body.decode("utf-8")) == {"authed": False}

    def test_request_denied_in_non_tty(self, env):
        """pytest 环境 stdin 非 TTY → ask_code 返回 False → 403。"""
        srv, _, _ = env
        code, _ = _post(srv, "/api/auth/request",
                        body=_auth_body(["content"]))
        assert code == 403

    def test_request_missing_code_400(self, env):
        """核对码缺失 / 非 6 位数字 → 400（fail-closed，连询问都不发生）。"""
        srv, _, _ = env
        for body in (b'{"groups":["content"]}',
                     b'{"groups":["content"],"code":"12ab"}',
                     b'{"groups":["content"],"code":"12345"}',
                     b'{"groups":["content"],"code":""}'):
            code, _ = _post(srv, "/api/auth/request", body=body)
            assert code == 400, body

    def test_request_bad_code_denied_in_non_tty_not_400(self, env):
        """码本身合法 → 走到询问；非 TTY → 403（而不是 400）。"""
        srv, _, _ = env
        code, _ = _post(srv, "/api/auth/request",
                        body=_auth_body(["content"], code="000000"))
        assert code == 403

    def test_manage_group_is_required_basic(self, env):
        """内置「授权管理」组：required + get://security/tokens/*/@self。"""
        from lectora.components.config import DEFAULT_AUTH_GROUPS

        g = DEFAULT_AUTH_GROUPS["manage"]
        assert g["type"] == "required"
        assert g["permission"] == ["get://security/tokens/*/@self"]
        srv, _, _ = env
        code, data = _json_dict(srv, "/api/auth/permissions")
        assert code == 200
        menu = {x["id"]: x for x in data["groups"]}
        assert menu["manage"]["type"] == "required"

    def test_info_without_cookie(self, env):
        """无 cookie：/api/auth/info 仍是 200 + authorized=False（面板要能显示）。"""
        srv, _, _ = env
        code, data = _json_dict(srv, "/api/auth/info")
        assert code == 200
        assert data == {"authorized": False}

    def test_info_without_manage_permission(self, env):
        """token 没有 @self 授权 → 未授权（fail-closed，不报错）。"""
        srv, lib, _ = env
        code, data = _json_dict(srv, "/api/auth/info", token=lib._test_token)
        assert code == 200
        assert data["authorized"] is False

    def test_info_with_manage_token(self, env):
        srv, lib, _ = env
        code, data = _json_dict(srv, "/api/auth/info", token=lib._manage_token)
        assert code == 200
        assert data["authorized"] is True
        assert data["prefix"] == "manage"
        assert "get://security/tokens/*/@self" in data["permissions"]

    def test_revoke_without_cookie_401(self, env):
        srv, _, _ = env
        code, _ = _post(srv, "/api/auth/revoke")
        assert code == 401

    def test_revoke_without_manage_permission_401(self, env):
        srv, lib, _ = env
        code, _ = _post(srv, "/api/auth/revoke", token=lib._test_token)
        assert code == 401

    def test_revoke_self_clears_cookie(self, env):
        """撤销自身：200 + revoked=True + Set-Cookie 置空；旧 token 立即失效。"""
        srv, lib, _ = env
        code, headers = _post_headers(srv, "/api/auth/revoke",
                                      token=lib._manage_token)
        assert code == 200
        assert "Max-Age=0" in (headers.get("Set-Cookie") or "")
        code, data = _json_dict(srv, "/api/auth/info",
                                token=lib._manage_token)
        assert data["authorized"] is False

    def test_minted_token_can_manage_and_revoke(self, env, monkeypatch):
        """申请到的 token 自带 manage 组：能看状态、能撤销自己。"""
        srv, _, _ = env
        _patch_ask(monkeypatch, answer=True)
        code, headers = _post_headers(srv, "/api/auth/request",
                                      body=_auth_body(["content"]))
        assert code == 200
        tok = _cookie_token(headers.get("Set-Cookie") or "")
        assert tok
        code, data = _json_dict(srv, "/api/auth/info", token=tok)
        assert data["authorized"] is True
        assert any("security/tokens/*/@self" in p
                   for p in data["permissions"])
        code, body = _post(srv, "/api/auth/revoke", token=tok)
        assert code == 200
        assert json.loads(body.decode("utf-8"))["revoked"] is True
        _, data = _json_dict(srv, "/api/auth/info", token=tok)
        assert data["authorized"] is False

    def test_revoke_only_self_keeps_history_tokens(self, env, monkeypatch):
        """撤销只退**当前这一枚**（``@self`` 传自身）——历史会话 token 不受影响。

        想退掉整个 ``browse`` 区请用前缀形态：``tokens/revoke/browse``
        （需要能覆盖该 URI 的权限，见 test_security_origin）。
        """
        srv, _, _ = env
        _patch_ask(monkeypatch, answer=True)
        toks = []
        for _ in range(2):                     # 同一浏览器先后授权两次
            code, headers = _post_headers(srv, "/api/auth/request",
                                          body=_auth_body(["content"]))
            assert code == 200
            toks.append(_cookie_token(headers.get("Set-Cookie") or ""))
        assert toks[0] and toks[1] and toks[0] != toks[1]
        code, body = _post(srv, "/api/auth/revoke", token=toks[1])
        assert code == 200
        assert json.loads(body.decode("utf-8"))["revoked"] is True
        _, data = _json_dict(srv, "/api/auth/info", token=toks[1])
        assert data["authorized"] is False     # 当前这枚失效
        _, data = _json_dict(srv, "/api/auth/info", token=toks[0])
        assert data["authorized"] is True      # 历史那枚仍在（要退区用前缀形态）

    def test_permissions_reports_asking_code(self, env):
        """菜单附带核对码位数（前端据此生成/显示；默认 6）。"""
        srv, _, _ = env
        code, data = _json_dict(srv, "/api/auth/permissions")
        assert code == 200
        assert data["asking_code"]["length"] == 6

    def test_permissions_menu(self, env):
        """权限组菜单来自 config：id / label / permission / type。"""
        srv, _, _ = env
        code, data = _json_dict(srv, "/api/auth/permissions")
        assert code == 200
        groups = data["groups"]
        ids = [g["id"] for g in groups]
        assert "content" in ids and "assets" in ids
        for g in groups:
            assert g["label"] and g["permission"]
            assert g["type"] in ("required", "default", "optional")

    def test_menu_from_config(self, env, patch_env, tmp_path):
        """config.json 定义权限组 → 菜单整体覆盖内置默认（保持顺序）。"""
        cfg = _cfg_with_groups(tmp_path, {
            "reader": {"label": "阅读", "permission": ["get://content/**"],
                       "type": "required"},
            "extra": {"label": "附加", "permission": ["get://assets/**"],
                      "type": "optional"},
        })
        patch_env(config=cfg)
        srv, _, _ = env
        code, data = _json_dict(srv, "/api/auth/permissions")
        assert code == 200
        assert [g["id"] for g in data["groups"]] == ["reader", "extra"]
        assert data["groups"][0]["type"] == "required"
        assert data["groups"][0]["permission"] == ["get://content/**"]

    def test_request_unknown_permissions(self, env, patch_env, tmp_path):
        """未知组名一律丢弃：只剩 required 组；一个 required 都没有 → 400。"""
        srv, _, _ = env
        # 内置默认组含 required 的 manage → 只授予它（走到询问；非 TTY → 403）
        code, _ = _post(srv, "/api/auth/request",
                        body=_auth_body(["__evil__"]))
        assert code == 403
        # 自定义组里没有 required → 全部不可用 → 400
        cfg = _cfg_with_groups(tmp_path, {
            "extra": {"label": "附加", "permission": ["get://assets/**"],
                      "type": "optional"},
        })
        patch_env(config=cfg)
        code, _ = _post(srv, "/api/auth/request",
                        body=_auth_body(["__evil__"]))
        assert code == 400

    def test_cookie_persisted_max_age(self, env, monkeypatch):
        """授权 cookie 持久化：Max-Age 跟随 token 续期绝对上限。

        默认 ``token-max-ttl`` = 2592000 秒（30 天），与旧 ``cookie-days``
        的默认值相同 —— 数值不变，语义已改为"活到 token 的绝对上限"。
        """
        srv, _, _ = env
        calls = _patch_ask(monkeypatch, answer=True)
        code, headers = _post_headers(srv, "/api/auth/request",
                                      body=_auth_body(["content"],
                                                      code="654321"))
        assert calls["codes"] == ["654321"], "终端应看到浏览器提交的核对码"
        assert code == 200
        sc = headers.get("Set-Cookie") or ""
        assert "HttpOnly" in sc
        assert "Max-Age=2592000" in sc

    def test_required_group_always_granted(self, env, patch_env, tmp_path,
                                           monkeypatch):
        """required 组始终授予（即便前端没有提交它）。"""
        cfg = _cfg_with_groups(tmp_path, {
            "reader": {"label": "阅读", "permission": ["get://content/**"],
                       "type": "required"},
            "export": {"label": "导出",
                       "permission": ["get://task/new/export"],
                       "type": "optional"},
        })
        patch_env(config=cfg)
        srv, _, _ = env
        _patch_ask(monkeypatch, answer=True)
        code, body = _post(srv, "/api/auth/request",
                           body=_auth_body(["export"]))
        assert code == 200
        assert json.loads(body.decode("utf-8"))["groups"] == [
            "reader", "export"]

    def test_asking_code_custom_length(self, env, patch_env, tmp_path,
                                       monkeypatch):
        """位数由 server.auth.asking-code.length 决定（这里 4 位）。"""
        cfg = _cfg_with_groups(tmp_path, {
            "reader": {"label": "阅读", "permission": ["get://content/**"],
                       "type": "optional"},
        }, asking_code={"length": 4})
        patch_env(config=cfg)
        srv, _, _ = env
        _, data = _json_dict(srv, "/api/auth/permissions")
        assert data["asking_code"]["length"] == 4
        code, _ = _post(srv, "/api/auth/request",
                        body=_auth_body(["reader"], code="123456"))
        assert code == 400, "位数不符必须拒绝"
        calls = _patch_ask(monkeypatch, answer=True)
        code, _ = _post(srv, "/api/auth/request",
                        body=_auth_body(["reader"], code="1234"))
        assert code == 200
        assert calls["codes"] == ["1234"]

    def test_asking_code_zero_uses_confirm(self, env, patch_env, tmp_path,
                                           monkeypatch):
        """length=0：不使用核对码 → 退回 y/N（不校验 code、不问 ask_code）。"""
        cfg = _cfg_with_groups(tmp_path, {
            "reader": {"label": "阅读", "permission": ["get://content/**"],
                       "type": "optional"},
        }, asking_code={"length": 0})
        patch_env(config=cfg)
        srv, _, _ = env
        _, data = _json_dict(srv, "/api/auth/permissions")
        assert data["asking_code"]["length"] == 0
        calls = _patch_confirm(monkeypatch, answer=True)
        code, body = _post(srv, "/api/auth/request",
                           body=json.dumps({"groups": ["reader"]}).encode())
        assert code == 200
        assert calls["n"] == 1
        assert json.loads(body.decode("utf-8"))["groups"] == ["reader"]

    def test_request_concurrent_shares_one_prompt(self, env, monkeypatch):
        """同一客户端的并发申请：只弹一次询问，共享同一次决定（全 200）。"""
        srv, _, _ = env
        calls = _patch_ask(monkeypatch, answer=True, delay=0.25)
        codes = _concurrent_posts(srv, 3, _auth_body(["content"],
                                                    client="page-1"))
        assert calls["n"] == 1, "同一客户端只应弹一次询问"
        assert codes == [200, 200, 200]

    def test_request_concurrent_denied(self, env, monkeypatch):
        """拒绝一次 → 并发的其余请求同为 403，且不再重复弹窗。"""
        srv, _, _ = env
        calls = _patch_ask(monkeypatch, answer=False, delay=0.25)
        codes = _concurrent_posts(srv, 3, _auth_body(["content"],
                                                     client="page-1"))
        assert calls["n"] == 1
        assert codes == [403, 403, 403]

    def test_concurrent_distinct_clients_ask_twice(self, env, monkeypatch):
        """异 client（不同页面/窗口）：各自用自己的码**单独再问一次**。"""
        srv, _, _ = env
        calls = _patch_ask(monkeypatch, answer=True, delay=0.2)

        out: dict = {}

        def worker(cid: str, cc: str) -> None:
            try:
                out[cid] = _post(srv, "/api/auth/request",
                                 body=_auth_body(["content"], code=cc,
                                                 client=cid))[0]
            except Exception as e:  # noqa: BLE001
                out[cid] = repr(e)

        ts = [threading.Thread(target=worker, args=("page-A", "111111")),
              threading.Thread(target=worker, args=("page-B", "222222"))]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=15)

        assert out == {"page-A": 200, "page-B": 200}
        assert calls["n"] == 2, "异客户端必须各自询问"
        assert sorted(calls["codes"]) == ["111111", "222222"]

    def test_same_client_distinct_codes_rejected(self, env, monkeypatch):
        """同 client 但核对码不同：不复用别人的决定（一个 200、一个 403）。"""
        srv, _, _ = env
        calls = _patch_ask(monkeypatch, answer=True, delay=0.2)

        out: dict = {}

        def worker(cc: str) -> None:
            try:
                out[cc] = _post(srv, "/api/auth/request",
                                body=_auth_body(["content"], code=cc,
                                                client="page-1"))[0]
            except Exception as e:  # noqa: BLE001
                out[cc] = repr(e)

        ts = [threading.Thread(target=worker, args=("111111",)),
              threading.Thread(target=worker, args=("222222",))]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=15)

        assert sorted(out.values()) == [200, 403]
        assert calls["n"] == 1

    def test_concurrent_distinct_groups_not_mixed(self, env, patch_env,
                                                  tmp_path, monkeypatch):
        """并发不同权限组：只弹一次询问，但各自签发 token（不混发）。"""
        # content 组按内置默认组的同一口径（正文 + 目录流 + 章节导航）
        cfg = _cfg_with_groups(tmp_path, {
            "content": {"label": "阅读",
                        "permission": ["get://content/**",
                                       "library://content/**"],
                        "type": "optional"},
            "assets": {"label": "资源", "permission": ["get://assets/**"],
                       "type": "optional"},
        })
        patch_env(config=cfg)
        srv, _, _ = env
        calls = _patch_ask(monkeypatch, answer=True, delay=0.25)

        out: dict = {}

        def worker(gid: str) -> None:
            try:
                code, headers = _post_headers(
                    srv, "/api/auth/request",
                    body=_auth_body([gid], client="page-1"))
                out[gid] = (code,
                            _cookie_token(headers.get("Set-Cookie") or ""))
            except Exception as e:  # noqa: BLE001
                out[gid] = (repr(e), "")

        ts = [threading.Thread(target=worker, args=(g,))
              for g in ("content", "assets")]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=15)

        assert calls["n"] == 1, "控制台询问只应弹一次"
        assert out["content"][0] == 200 and out["assets"][0] == 200
        tok_c, tok_a = out["content"][1], out["assets"][1]
        assert tok_c and tok_a and tok_c != tok_a, \
            "不同权限组必须各自签发 token"
        # 权限不混：content token 读 assets 被拒，assets token 读正文被拒
        code, _ = _get(srv, "/api/chapter?path=test.md", token=tok_c)
        assert code == 200
        code, _ = _get(srv, "/api/internal?uri=" + quote(
            "get://assets/cache/none.png", safe=""), token=tok_c)
        assert code == 401
        code, _ = _get(srv, "/api/chapter?path=test.md", token=tok_a)
        assert code == 401


# --------------------------------------------------------------------------- #
# /api/auth/renew（续期）与 cookie 对齐
# --------------------------------------------------------------------------- #

class TestApiAuthRenew:
    """签发 → 续期 → 上限；cookie 存活跟随绝对上限。"""

    @staticmethod
    def _cfg(tmp_path, **auth):
        """只写 server.auth 的配置文件（不写 groups → 用内置默认组）。"""
        data = tmp_path / "data"
        data.mkdir(parents=True, exist_ok=True)
        (data / "config.json").write_text(
            json.dumps({"server": {"auth": auth}}, ensure_ascii=False),
            encoding="utf-8")
        return make_config(root=tmp_path)

    @staticmethod
    def _mint(srv, monkeypatch) -> str:
        _patch_ask(monkeypatch, answer=True)
        code, headers = _post_headers(srv, "/api/auth/request",
                                      body=_auth_body(["content"]))
        assert code == 200
        return _cookie_token(headers.get("Set-Cookie") or "")

    @staticmethod
    def _renew(srv, token: str) -> tuple[int, dict]:
        code, body = _post(srv, "/api/auth/renew", token=token)
        return code, (json.loads(body.decode("utf-8")) if body else {})

    def test_info_reports_renew(self, env, monkeypatch):
        """摘要带上续期状态：可续 / 单次时长 / 绝对上限 + 当前过期时间。"""
        srv, _, _ = env
        tok = self._mint(srv, monkeypatch)
        code, data = _json_dict(srv, "/api/auth/info", token=tok)
        assert code == 200
        assert data["renew"]["allowed"] is True
        assert data["renew"]["max_duration"] == 86400.0    # token-ttl 默认
        assert data["renew"]["max_expires_at"] > 0         # 30 天绝对上限
        assert data["expires_at"] > 0                      # 短有效期

    def test_renew_extends_expiry(self, env, monkeypatch):
        srv, _, _ = env
        tok = self._mint(srv, monkeypatch)
        _, before = _json_dict(srv, "/api/auth/info", token=tok)

        code, data = self._renew(srv, tok)
        assert code == 200 and data["ok"] is True
        assert data["expires_at"] > before["expires_at"]

        # 摘要与续期结果一致（同一枚 token 的元数据）
        _, after = _json_dict(srv, "/api/auth/info", token=tok)
        assert after["expires_at"] == data["expires_at"]

    def test_renew_without_cookie_is_401(self, env):
        srv, _, _ = env
        code, _ = _post(srv, "/api/auth/renew")
        assert code == 401

    def test_renew_without_policy_is_401(self, env):
        """未授予续期策略的 token（如管理 token）→ 401，不是 500。"""
        srv, lib, _ = env
        code, data = self._renew(srv, lib._manage_token)
        assert code == 401
        assert "不可续期" in data["error"]

    def test_ttl_zero_means_no_expiry_no_policy(self, env, patch_env,
                                                tmp_path, monkeypatch):
        patch_env(config=self._cfg(tmp_path, **{"token-ttl": 0}))
        srv, _, _ = env
        tok = self._mint(srv, monkeypatch)
        _, data = _json_dict(srv, "/api/auth/info", token=tok)
        assert data["expires_at"] == 0                     # 不过期
        assert data["renew"]["allowed"] is False           # 也不需要续期
        assert self._renew(srv, tok)[0] == 401

    def test_cookie_max_age_follows_cap(self, env, patch_env, tmp_path,
                                       monkeypatch):
        patch_env(config=self._cfg(tmp_path, **{"cookie-days": 30,
                                                "token-max-ttl": 600}))
        srv, _, _ = env
        _patch_ask(monkeypatch, answer=True)
        code, headers = _post_headers(srv, "/api/auth/request",
                                      body=_auth_body(["content"]))
        assert code == 200
        assert "Max-Age=600" in (headers.get("Set-Cookie") or "")

    def test_cookie_falls_back_to_days(self, env, patch_env, tmp_path,
                                      monkeypatch):
        """上限为 0（不限制）→ cookie 退回 cookie-days。"""
        patch_env(config=self._cfg(tmp_path, **{"cookie-days": 7,
                                                "token-max-ttl": 0}))
        srv, _, _ = env
        _patch_ask(monkeypatch, answer=True)
        code, headers = _post_headers(srv, "/api/auth/request",
                                      body=_auth_body(["content"]))
        assert code == 200
        assert "Max-Age=604800" in (headers.get("Set-Cookie") or "")

    def test_cookie_is_session_when_both_zero(self, env, patch_env, tmp_path,
                                             monkeypatch):
        patch_env(config=self._cfg(tmp_path, **{"cookie-days": 0,
                                                "token-max-ttl": 0}))
        srv, _, _ = env
        _patch_ask(monkeypatch, answer=True)
        code, headers = _post_headers(srv, "/api/auth/request",
                                      body=_auth_body(["content"]))
        assert code == 200
        sc = headers.get("Set-Cookie") or ""
        assert "HttpOnly" in sc and "Max-Age" not in sc     # 会话级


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
        mgr = Session.current().tasks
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
        mgr = sess.tasks
        task = mgr.create("export", tid, web=True)
        p = task.product_dir() / "out.txt"
        p.write_bytes(b"hello")
        task.add_file("out.txt", p)
        mgr.finish(task)

        sess._resources.pop("tasks")      # 模拟进程重启：丢掉内存表，从索引重建
        restored = sess.tasks.get("export", tid)
        assert restored is not None
        assert restored.snapshot["state"] == "done"

        code, body = _get(srv, f"/tasks/export/{tid}/out.txt",
                           token=lib._test_token)
        assert code == 200
        assert body == b"hello"


# --------------------------------------------------------------------------- #
# 404
# --------------------------------------------------------------------------- #

class TestNotFound:
    def test_404(self, env):
        srv, _, _ = env
        code, _ = _get(srv, "/no/such/path")
        assert code == 404


# --------------------------------------------------------------------------- #
# HEAD（静态资源/首页回头部，其余 405）
# --------------------------------------------------------------------------- #

class TestHead:
    def test_static_head_headers_without_body(self, env):
        srv, _, _ = env
        code, headers, body = _head(srv, "/static/00-core.js")
        assert code == 200
        assert int(headers["Content-Length"]) > 0
        assert headers["Content-Type"].startswith("application/javascript")
        assert body == b""

    def test_index_head(self, env):
        srv, _, _ = env
        code, headers, body = _head(srv, "/")
        assert code == 200
        assert headers["Content-Type"].startswith("text/html")
        assert int(headers["Content-Length"]) > 0
        assert body == b""

    def test_static_head_missing_is_404(self, env):
        srv, _, _ = env
        code, _, _ = _head(srv, "/static/nope.js")
        assert code == 404

    def test_api_head_is_405(self, env):
        srv, _, _ = env
        code, headers, body = _head(srv, "/api/tree")
        assert code == 405
        assert headers.get("Allow") == "GET"
        assert body == b""