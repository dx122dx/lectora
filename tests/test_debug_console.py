# -*- coding: utf-8 -*-
"""``/debug`` 调试控制台：开关、会话门、沙箱与结果降级。

端点测试起真实 HTTP server（随机端口）打 ``/debug/*``；REPL 与渲染直接调
``debug.repl``，不必为每条语法都绕一圈 HTTP。
"""
from __future__ import annotations

import io
import json
import logging
import threading
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from src.content.library import Library
from src.core.config import AppConfig
from src.core.session import Session
from src.resource.uri import Response
from src.security import DEFAULT_PERMISSIONS, TokenStr
from src.webview import debug as debug_pkg
from src.webview.debug import repl
from src.webview.debug.context import WebApi, WebApiError
from src.webview.debug.sessions import SessionNotFound, SessionStore
from src.webview.server import ExportServer

# 与 auth.py::_AUTH_PROBE 同一探针：任何正常签发的 token 都必然包含它。
_PROBE = "get://security/tokens/query/@self"


# --------------------------------------------------------------------------- #
# HTTP 辅助
# --------------------------------------------------------------------------- #

def _get(srv, path: str, *, token: str = "") -> tuple[int, bytes]:
    host, port = srv.server_address[:2]
    headers = {"Cookie": f"lgqm_token={token}"} if token else {}
    req = Request(f"http://{host}:{port}{path}", headers=headers)
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()
    except HTTPError as e:
        return e.code, e.read()


def _post(srv, path: str, *, token: str = "",
          payload: Any = None) -> tuple[int, bytes]:
    host, port = srv.server_address[:2]
    headers = {"Cookie": f"lgqm_token={token}"} if token else {}
    data = b""
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = Request(f"http://{host}:{port}{path}", data=data,
                  headers=headers, method="POST")
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()
    except HTTPError as e:
        return e.code, e.read()


def _state(srv, token: str, *, session_id: str | None = None) -> dict:
    payload = {"sessionId": session_id} if session_id else {}
    code, body = _post(srv, "/debug/api/session", token=token, payload=payload)
    assert code == 200, body
    return json.loads(body)


def _exec(srv, token: str, session_id: str, code_text: str, *,
          context: str | None = None) -> tuple[int, dict]:
    payload: dict[str, Any] = {"sessionId": session_id, "code": code_text}
    if context is not None:
        payload["context"] = context
    status, body = _post(srv, "/debug/api/exec", token=token, payload=payload)
    return status, json.loads(body)


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #

@pytest.fixture
def debug_env(tmp_path, app_env, root_token):
    """工厂：按需生成开关状态的服务器（同一测试可建多台）。"""
    servers: list[ExportServer] = []
    (tmp_path / "content").mkdir(parents=True, exist_ok=True)
    (tmp_path / "content" / "_index.md").write_text(
        "---\ntitle: 根\ntype: volume\n---\n", encoding="utf-8")

    def build(*, enabled: bool = True, **debug_cfg: Any) -> ExportServer:
        data = tmp_path / "data"
        data.mkdir(parents=True, exist_ok=True)
        (data / "config.json").write_text(
            json.dumps({"server": {"debug": {"enabled": enabled,
                                             **debug_cfg}}},
                       ensure_ascii=False),
            encoding="utf-8")
        config = AppConfig(root=tmp_path)
        lib = Library(config)
        tasks = tmp_path / "tasks"
        tasks.mkdir(exist_ok=True)
        app_env(assets=lib.assets_dir, content=tmp_path / "content",
                data=data, tasks=tasks, lib=lib, config=config)
        srv = ExportServer(("127.0.0.1", 0), lib, tasks,
                           parent_token=Session.current().cli_token)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv

    yield build
    for srv in servers:
        srv.shutdown()
        srv.server_close()


@pytest.fixture
def dbg_token(root_token):
    """派生一个能通过 ``_AUTH_PROBE`` 的浏览器 token（文本形态）。"""
    def make(note: str = "debug") -> str:
        return str(Session.current().security.derive(
            root_token, (*DEFAULT_PERMISSIONS, _PROBE),
            prefix="dbg", note=note))
    return make


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def debug_logs():
    """收集 ``webview.debug`` 的日志记录（验证会话/执行留痕）。"""
    old_level = debug_pkg.log.level
    handler = _ListHandler()
    debug_pkg.log.setLevel(logging.DEBUG)
    debug_pkg.log.addHandler(handler)
    yield handler.records
    debug_pkg.log.removeHandler(handler)
    debug_pkg.log.setLevel(old_level)


# --------------------------------------------------------------------------- #
# 开关
# --------------------------------------------------------------------------- #

class TestGate:
    def test_disabled_hides_whole_subtree(self, debug_env):
        srv = debug_env(enabled=False)
        assert _get(srv, "/debug")[0] == 404
        assert _get(srv, "/debug/static/debug.js")[0] == 404
        assert _post(srv, "/debug/api/session", payload={})[0] == 404
        assert _post(srv, "/debug/api/exec", payload={})[0] == 404

    def test_page_and_assets(self, debug_env):
        srv = debug_env()
        code, body = _get(srv, "/debug")
        assert code == 200
        assert b"/debug/static/debug.js" in body
        assert _get(srv, "/debug/")[0] == 200
        assert _get(srv, "/debug/static/debug.css")[0] == 200
        assert _get(srv, "/debug/static/missing.js")[0] == 404
        assert _get(srv, "/debug/other")[0] == 404

    def test_session_requires_valid_token(self, debug_env, dbg_token):
        srv = debug_env()
        assert _post(srv, "/debug/api/session", payload={})[0] == 401
        assert _post(srv, "/debug/api/session", token="garbage",
                     payload={})[0] == 401
        assert _post(srv, "/debug/api/session", token=dbg_token(),
                     payload={})[0] == 200


# --------------------------------------------------------------------------- #
# 会话门
# --------------------------------------------------------------------------- #

class TestSessionGate:
    def test_state_has_self_context(self, debug_env, dbg_token):
        srv = debug_env()
        state = _state(srv, dbg_token())
        assert state["sessionId"]
        assert state["current"] == "self"
        assert [c["name"] for c in state["contexts"]] == ["self"]
        assert len(state["sessionId"]) >= 16

    def test_same_id_is_resumed(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        first = _state(srv, token)
        again = _state(srv, token, session_id=first["sessionId"])
        assert again["sessionId"] == first["sessionId"]

    def test_other_token_cannot_use_id(self, debug_env, dbg_token):
        """别的 token 拿到 sessionId 也用不了：按「不存在」处理，不泄露归属。"""
        srv = debug_env()
        owner, other = dbg_token(), dbg_token("other")
        sid = _state(srv, owner)["sessionId"]
        assert _exec(srv, other, sid, "1 + 1")[0] == 410
        assert _post(srv, "/debug/api/contexts/select", token=other,
                     payload={"sessionId": sid, "name": "self"})[0] == 410
        assert _exec(srv, owner, sid, "1 + 1")[0] == 200

    def test_exec_needs_session(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        assert _post(srv, "/debug/api/exec", token=token,
                     payload={"code": "1"})[0] == 400
        assert _post(srv, "/debug/api/exec", token=token,
                     payload={"sessionId": "nope", "code": "1"})[0] == 410
        state = _state(srv, token)
        assert _post(srv, "/debug/api/exec", token=token,
                     payload={"sessionId": state["sessionId"]})[0] == 400

    def test_close_then_gone(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        assert _post(srv, "/debug/api/close", token=token,
                     payload={"sessionId": sid})[0] == 200
        assert _exec(srv, token, sid, "1")[0] == 410
        assert _post(srv, "/debug/api/close", token=token,
                     payload={"sessionId": sid})[0] == 410


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #

class TestExec:
    def test_print_and_expression(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        status, data = _exec(srv, token, sid, 'print("hi")\n1 + 2')
        assert status == 200
        assert data["ok"] is True
        assert data["stdout"] == "hi\n"
        assert data["value"] == ""

        status, data = _exec(srv, token, sid, 'x = 41\nprint(x)')
        assert data["stdout"] == "41\n"
        status, data = _exec(srv, token, sid, "x + 1")
        assert data["value"] == "42"
        assert data["valueType"] == "int"

    def test_src_proxy_follows_config(self, debug_env, dbg_token):
        srv = debug_env(proxied={"src": {"resource": {"uri": "__all__"}}})
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        # 名称来源里导出的名字解析成真实对象（这里是 uri.Response 类）。
        status, data = _exec(srv, token, sid, "src.resource.uri.Response")
        assert status == 200
        assert data["ok"] is True
        assert "Response" in data["value"]
        # 名单没配的一级，和普通未定义名字一样报错。
        status, data = _exec(srv, token, sid, "src.webview")
        assert data["ok"] is False
        assert "本层可用：resource" in data["error"]

    def test_import_is_blocked(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        # 下划线开头的名字在编译期就被拒（够不到 __import__ / __builtins__）
        status, data = _exec(srv, token, sid, "__import__('os').getcwd()")
        assert status == 200
        assert data["ok"] is False
        assert "invalid variable name" in data["error"]
        status, data = _exec(srv, token, sid, "open('/etc/passwd')")
        assert data["ok"] is False
        assert "NameError" in data["error"]

    def test_user_errors_stay_200(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        status, data = _exec(srv, token, sid, "def f(:")
        assert status == 200
        assert data["ok"] is False
        assert data["error"].startswith("SyntaxError")
        status, data = _exec(srv, token, sid, "1 / 0")
        assert status == 200
        assert data["error"].startswith("ZeroDivisionError")

    def test_facade_and_webapi_are_bound(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        _, data = _exec(srv, token, sid, "ctx.name")
        assert data["value"] == "self"
        assert data["context"] == "self"
        # webapi 走真实回环：同一 token 打本机 /api/*
        _, data = _exec(srv, token, sid, 'webapi.get("/api/auth/check")')
        assert data["ok"] is True
        assert '"authed": true' in data["value"]

    def test_long_code_rejected(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        status, _ = _exec(srv, token, sid, "1" + " " * 200_001)
        assert status == 413

    def test_timeout_returns_error(self, debug_env, dbg_token):
        srv = debug_env(**{"exec-timeout": 0.2})
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        status, data = _exec(srv, token, sid, "while True:\n    pass")
        assert status == 200
        assert data["ok"] is False
        assert "执行超时" in data["error"]


# --------------------------------------------------------------------------- #
# help()
# --------------------------------------------------------------------------- #

class TestHelp:
    def test_no_args_lists_namespace(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        _exec(srv, token, sid, "x = 41")
        _, data = _exec(srv, token, sid, "help()")
        assert data["ok"] is True
        assert "当前上下文：self" in data["value"]
        assert "x = 41" in data["value"]
        assert "可用内建" in data["value"]

    def test_arg_shows_doc_attrs_and_signature(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        _, data = _exec(srv, token, sid, "help(ctx)")
        assert "DebugContext：self" in data["value"]
        assert "facade" in data["value"] and "webapi" in data["value"]
        _, data = _exec(srv, token, sid, "help(webapi.get)")
        assert "签名：" in data["value"]
        assert "path" in data["value"]
        assert "文档：" in data["value"]
        _, data = _exec(srv, token, sid, "help(webapi)")
        assert "方法（2）：" in data["value"]
        assert "get(path: str" in data["value"]
        assert "post(path: str" in data["value"]


# --------------------------------------------------------------------------- #
# 上下文管理
# --------------------------------------------------------------------------- #

class TestContexts:
    def test_register_keeps_current_and_hides_secret(self, debug_env,
                                                     dbg_token):
        srv = debug_env()
        owner, other = dbg_token(), dbg_token("other")
        sid = _state(srv, owner)["sessionId"]
        status, raw = _post(srv, "/debug/api/contexts", token=owner,
                            payload={"sessionId": sid, "name": "admin",
                                     "token": other})
        assert status == 200
        assert other not in raw.decode("utf-8")
        state = json.loads(raw)
        assert [c["name"] for c in state["contexts"]] == ["self", "admin"]
        assert state["current"] == "self"
        status, data = _exec(srv, owner, sid, "get_ctx('admin').name")
        assert status == 200
        assert data["value"] == "admin"
        assert data["context"] == "self"

        status, raw = _post(srv, "/debug/api/contexts/select", token=owner,
                            payload={"sessionId": sid, "name": "admin"})
        assert status == 200
        assert json.loads(raw)["current"] == "admin"
        assert _exec(srv, owner, sid, "ctx.name")[1]["value"] == "admin"

    def test_duplicate_name_and_bad_input(self, debug_env, dbg_token):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        body = {"sessionId": sid, "name": "self", "token": token}
        assert _post(srv, "/debug/api/contexts", token=token,
                     payload=body)[0] == 409
        body = {"sessionId": sid, "name": "bad", "token": "不是 token"}
        assert _post(srv, "/debug/api/contexts", token=token,
                     payload=body)[0] == 400
        body = {"sessionId": sid, "name": "  ", "token": token}
        assert _post(srv, "/debug/api/contexts", token=token,
                     payload=body)[0] == 400
        assert _post(srv, "/debug/api/contexts/select", token=token,
                     payload={"sessionId": sid, "name": "ghost"})[0] == 400


# --------------------------------------------------------------------------- #
# 日志（启动 WARNING 之外的三条留痕）
# --------------------------------------------------------------------------- #

class TestLogging:
    def test_create_exec_and_context_are_logged(self, debug_env, dbg_token,
                                               debug_logs):
        srv = debug_env()
        token = dbg_token()
        sid = _state(srv, token)["sessionId"]
        _exec(srv, token, sid, "1 + 1")
        _post(srv, "/debug/api/contexts", token=token,
              payload={"sessionId": sid, "name": "admin", "token": token})
        messages = [(r.levelno, r.getMessage()) for r in debug_logs]
        assert any(lv == logging.INFO and "会话已创建" in m
                   for lv, m in messages)
        assert any(lv == logging.DEBUG and "exec" in m and "ok=True" in m
                   for lv, m in messages)
        assert any(lv == logging.INFO and "上下文已注册" in m
                   for lv, m in messages)


# --------------------------------------------------------------------------- #
# REPL / 渲染（不经过 HTTP）
# --------------------------------------------------------------------------- #

class _FakeCtx:
    """repl 只用到 name / summary / facade / webapi 这几个面。"""

    name = "self"
    facade = None
    webapi = None

    def summary(self) -> dict[str, str]:
        return {"name": self.name, "kind": "test", "prefix": "fake"}


def _ctx() -> Any:
    return _FakeCtx()


class TestRepl:
    def test_eval_returns_value(self):
        result = repl.run("40 + 2", _ctx(), {}, {}, max_output=0, timeout=0)
        assert result == {"ok": True, "stdout": "", "value": "42",
                          "valueType": "int", "error": ""}

    def test_value_type_is_qualified(self):
        # 内置类型用短名，自定义类型带模块前缀，同名类才分得清。
        assert repl.run("40 + 2", _ctx(), {}, {},
                        max_output=0, timeout=0)["valueType"] == "int"
        obj = repl.run("ctx", _ctx(), {}, {},
                       max_output=0, timeout=0)["valueType"]
        assert obj == f"{_FakeCtx.__module__}.{_FakeCtx.__qualname__}"
        assert repl._type_name(_FakeCtx()) == obj

    def test_statement_has_no_value_type(self):
        result = repl.run("y = 1", _ctx(), {}, {}, max_output=0, timeout=0)
        assert result["value"] == ""
        assert result["valueType"] == ""

    def test_print_is_collected_once(self):
        store: dict[str, Any] = {}
        first = repl.run('print("a")', _ctx(), store, {}, max_output=0,
                         timeout=0)
        assert first["stdout"] == "a\n"
        second = repl.run("1", _ctx(), store, {}, max_output=0, timeout=0)
        assert second["stdout"] == ""

    def test_help_lists_namespace(self):
        ctx = _ctx()
        store: dict[str, Any] = {}
        repl.run("x = 41", ctx, store, {}, max_output=0, timeout=0)
        result = repl.run("help()", ctx, store, {}, max_output=0, timeout=0)
        assert result["ok"] is True
        assert "当前上下文：self" in result["value"]
        assert "x = 41" in result["value"]
        assert "可用内建" in result["value"]

    def test_help_describes_object(self):
        result = repl.run("help(ctx)", _ctx(), {}, {}, max_output=0, timeout=0)
        assert f"类型：{_FakeCtx.__module__}.{_FakeCtx.__qualname__}" \
            in result["value"]
        # 方法带签名、属性带类型，两组分开列；内置类型仍是短名。
        assert "方法（1）：" in result["value"]
        assert "summary() -> dict[str, str]" in result["value"]
        assert "属性（3）：" in result["value"]
        assert "facade: NoneType" in result["value"]
        assert "webapi: NoneType" in result["value"]

    def test_help_signature_and_doc(self):
        result = repl.run("help(sorted)", _ctx(), {}, {}, max_output=0,
                          timeout=0)
        assert "签名：" in result["value"]
        assert "文档：" in result["value"]

    def test_help_doc_not_truncated(self):
        expected = (str.split.__doc__ or "").strip().splitlines()
        assert len(expected) > 6  # 只有长文档才验证得出"没被截断"
        assert expected[-1].strip() in repl._describe(str.split)

    def test_get_ctx_returns_registered(self):
        other = _ctx()
        other.name = "admin"
        contexts = {"self": _ctx(), "admin": other}
        result = repl.run("get_ctx('admin').name", _ctx(), {}, contexts,
                          max_output=0, timeout=0)
        assert result["value"] == "admin"
        missing = repl.run("get_ctx('ghost')", _ctx(), {}, contexts,
                           max_output=0, timeout=0)
        assert missing["ok"] is False
        assert "没有名为" in missing["error"]

    def test_import_and_dunder_blocked(self):
        store: dict[str, Any] = {}
        assert repl.run("__import__('os')", _ctx(), store, {},
                        max_output=0, timeout=0)["ok"] is False
        assert repl.run("().__class__", _ctx(), store, {},
                        max_output=0, timeout=0)["ok"] is False

    def test_output_and_stdout_truncated(self):
        result = repl.run("'x' * 100", _ctx(), {}, {}, max_output=20,
                          timeout=0)
        assert result["value"].startswith("x" * 20)
        assert "已截断，共 100 字符" in result["value"]
        result = repl.run("print('y' * 100)", _ctx(), {}, {}, max_output=20,
                          timeout=0)
        assert "已截断" in result["stdout"]

    def test_timeout_interrupts_python_loop(self):
        result = repl.run("while True:\n    pass", _ctx(), {}, {},
                          max_output=0, timeout=0.3)
        assert result["ok"] is False
        assert "执行超时" in result["error"]
        # 打断的是线程本身，不是"放弃等待"：超时返回时执行线程已经结束。
        assert not [t for t in threading.enumerate()
                    if t.name == "debug-exec"]

    def test_timeout_cannot_kill_blocked_c_call(self):
        store = repl.new_globals()
        store["time"] = time
        result = repl.run("time.sleep(1)", _ctx(), store, {},
                          max_output=0, timeout=0.05)
        assert result["ok"] is False
        assert "无法中断" in result["error"]

    def test_timeout_zero_means_unlimited(self):
        result = repl.run("40 + 2", _ctx(), {}, {}, max_output=0, timeout=0)
        assert result["value"] == "42"

    def test_display_degrades_unserializable(self):
        shown = repl._display(Response(kind="value", data={"a": [1, 2]}), 0)
        assert shown["kind"] == "value"
        assert shown["data"] == {"a": [1, 2]}
        assert repl._display(b"abc", 0) == "<bytes 3>"
        io_shown = repl._display(io.BytesIO(b"abc"), 0)
        assert io_shown["$io"] == ""
        assert io_shown["closed"] is False

    def test_display_depth_and_items_capped(self):
        deep: Any = 1
        for _ in range(repl._MAX_DEPTH + 2):
            deep = [deep]
        assert "层级过深" in json.dumps(repl._display(deep, 0),
                                        ensure_ascii=False)
        many = list(range(repl._MAX_ITEMS + 5))
        shown = repl._display(many, 0)
        assert len(shown) == repl._MAX_ITEMS + 1
        assert "还有" in shown[-1]


# --------------------------------------------------------------------------- #
# src 代理（配置驱动的下钻）
# --------------------------------------------------------------------------- #

_PROXIED: dict[str, Any] = {
    "src": {
        "resource": {"uri": "__all__"},
        "webview": {"debug": {"repl": ["new_globals", "run"]}},
    }
}


def _proxy_run(code: str) -> dict:
    return repl.run(code, _ctx(), {}, {}, max_output=0, timeout=0,
                    proxied=_PROXIED)


class TestSrcProxy:
    def test_node_is_a_proxy(self):
        result = _proxy_run("src.resource")
        assert result["value"].startswith("(Proxied) <module 'src.resource'")
        assert result["valueType"] == "(Proxied) <module 'src.resource'>"

    def test_name_source_is_still_a_node(self):
        # "__all__" 只是名称来源：这一层仍是代理，help 才列得出它导出的名字。
        result = _proxy_run("src.resource.uri")
        assert result["value"].startswith("(Proxied) <module 'src.resource.uri'")

    def test_unresolvable_node_reports_in_repr(self):
        # 名单指向无法导入的模块：repr 照样给文本，把原因写在括号里。
        result = repl.run("src.missing", _ctx(), {}, {}, max_output=0,
                          timeout=0, proxied={"src": {"missing": ["x"]}})
        assert result["ok"] is True
        assert result["value"].startswith("(Proxied) <无法解析：")
        assert result["valueType"].startswith("(Proxied) <无法解析：")

    def test_listed_name_is_the_real_object(self):
        result = _proxy_run("src.resource.uri.Response")
        assert result["ok"] is True
        assert "Response" in result["value"]

    def test_explicit_list_leaf(self):
        result = _proxy_run("src.webview.debug.repl.run")
        assert result["ok"] is True
        assert "run" in result["value"]

    def test_unlisted_name_lists_siblings(self):
        result = _proxy_run("src.nope")
        assert result["ok"] is False
        assert "ProxiedNameError" in result["error"]
        assert "本层可用：resource、webview" in result["error"]

    def test_unlisted_name_inside_source(self):
        result = _proxy_run("src.resource.nope")
        assert result["ok"] is False
        assert "本层可用：uri" in result["error"]

    def test_empty_config_rejects_everything(self):
        result = repl.run("src.resource", _ctx(), {}, {},
                          max_output=0, timeout=0)
        assert result["ok"] is False
        assert "本层可用：（无）" in result["error"]

    def test_missing_name_source_explains(self):
        # src/__init__.py 没有 __all__：名称来源读不到时要指名道姓。
        result = repl.run("src.resource", _ctx(), {}, {}, max_output=0,
                          timeout=0, proxied={"src": "__all__"})
        assert result["ok"] is False
        assert "__all__" in result["error"]

    def test_assignment_rejected(self):
        assert _proxy_run("src.resource = 1")["ok"] is False

    def test_internal_names_are_not_reachable(self):
        # _names / _qualified 是宿主侧接口，沙箱里访问下划线名一律被拒。
        assert _proxy_run("src._names")["ok"] is False
        assert _proxy_run("src._qualified")["ok"] is False

    def test_help_lists_allowed_members_only(self):
        text = _proxy_run("help(src)")["value"]
        assert "类型：(Proxied) <module 'src'>" in text
        # 文档照真实对象（src 包的 docstring），成员只遍历名单。
        assert "文档：" in text and "临高启明本地阅读器" in text
        assert "属性（2）：" in text
        assert "  resource: <module 'src.resource'>" in text
        assert "  webview: <module 'src.webview'>" in text
        # 真实模块里有、但名单没配的成员不该出现。
        assert "  markdown" not in text

    def test_help_expands_name_source(self):
        text = _proxy_run("help(src.resource.uri)")["value"]
        assert "  Response" in text
        assert "  parse_resource" in text
        # __all__ 之外的模块成员不该出现。
        assert "  dataclass" not in text


class TestProxiedImport:
    """``import`` 走同一份名单：拿到的始终是代理，属性判断交给 proxy。"""

    def test_import_src_binds_the_proxy(self):
        result = _proxy_run("import src.resource.uri\n"
                            "print(src.resource.uri.Response)")
        assert result["ok"] is True
        assert "Response" in result["stdout"]

    def test_from_import_goes_through_the_list(self):
        result = _proxy_run("from src.resource import uri\nprint(uri)")
        assert result["stdout"].strip().startswith(
            "(Proxied) <module 'src.resource.uri'")

    def test_from_import_unknown_name(self):
        result = _proxy_run("from src.resource.uri import nope")
        assert result["ok"] is False
        assert "本层可用" in result["error"]

    def test_import_other_root(self):
        result = repl.run("import re\nprint(re.compile)", _ctx(), {}, {},
                          max_output=0, timeout=0,
                          proxied={"re": ["compile", "match"]})
        assert result["ok"] is True
        assert "compile" in result["stdout"]

    def test_import_unknown_root(self):
        result = _proxy_run("import os")
        assert result["ok"] is False
        assert "可导入的根" in result["error"]

    def test_star_import_rejected(self):
        assert _proxy_run("from src import *")["ok"] is False

    def test_import_past_the_terminal_rejected(self):
        result = repl.run("import src.resource.uri.Response", _ctx(), {}, {},
                          max_output=0, timeout=0,
                          proxied={"src": {"resource": ["uri"]}})
        assert result["ok"] is False
        assert "名单终点" in result["error"]


class TestWebApiGuard:
    def test_rejects_non_api_paths(self, dbg_token):
        token = TokenStr.of(dbg_token())
        assert token is not None
        api = WebApi(token, "http://127.0.0.1:9")
        with pytest.raises(WebApiError):
            api.get("/debug")
        with pytest.raises(WebApiError):
            api.get("http://example.com/api/x")
        with pytest.raises(WebApiError):
            api.post("api/x", {})


class TestSessionStore:
    def test_cross_owner_is_indistinguishable(self):
        store = SessionStore()
        session = store.create("owner-a", ttl=0, max_sessions=4)
        with pytest.raises(SessionNotFound):
            store.get(session.id, "owner-b")
        assert store.get(session.id, "owner-a") is session

    def test_idle_session_is_swept(self):
        store = SessionStore()
        session = store.create("a", ttl=0, max_sessions=4)
        session.last_used -= 10
        store.sweep(5)
        with pytest.raises(SessionNotFound):
            store.get(session.id, "a")

    def test_least_recently_used_is_evicted(self):
        store = SessionStore()
        first = store.create("a", ttl=0, max_sessions=2)
        first.last_used -= 10
        second = store.create("a", ttl=0, max_sessions=2)
        third = store.create("a", ttl=0, max_sessions=2)
        with pytest.raises(SessionNotFound):
            store.get(first.id, "a")
        assert store.get(second.id, "a") is second
        assert store.get(third.id, "a") is third
