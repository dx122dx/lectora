# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""WebView 鉴权：cookie / 授权管理面 / token 续期。"""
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

pytestmark = pytest.mark.e2e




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
        assert data["name"] == "manage"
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

        默认 ``token-max-ttl`` = 2592000 秒（30 天），语义是「活到 token 的
        绝对上限」。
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
                       "permission": ["get://task/create/export**"],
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
