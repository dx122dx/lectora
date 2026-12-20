# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""源执行期凭证（``pipeline/source.py::source_permissions``）的权限语义。

锁定的关键点：模块 assets 的 URI 里 ``<ns>:<name>`` 是**一整段** —— 模式
必须写 ``modules/<ns>:*/**``；写成 ``modules/<ns>/**`` 会因 ``<ns>`` 后
多要求一个 ``/`` 而匹配不到（真实来源：站点缓存区曾因此在运行期报
「未授权」）。
"""
from __future__ import annotations

from lectora.components.pipeline.source import source_permissions
from lectora.components.security import TokenKind, TokenLike
from lectora.core.session import Session
from lectora.components.security.component import SecurityComponent

_NS = "sudugu"
_NAME = "sudugu-51"


def _token(root_token) -> TokenLike:
    sec = Session.current().get[SecurityComponent]()
    return sec.derive(root_token, list(source_permissions(_NS, _NAME)),
                      kind=TokenKind.EPHEMERAL,
                      name=None, ttl=60,
                      note="test:source-perms")


class TestSourcePermissions:
    def test_owned_zones_allowed(self, root_token):
        tok = _token(root_token)
        sec = Session.current().get[SecurityComponent]()
        for uri in (
            f"json://assets/sources/{_NS}:{_NAME}/constants.json",
            f"open://assets/sources/{_NS}:{_NAME}/cache/x.bin",
            f"json://assets/plugins/{_NS}/urls.json",
            f"open://assets/plugins/{_NS}/urls.json",
            # 模块段是 `ns:name` 一整段：`<ns>:*` 必须能匹配
            f"json://assets/modules/{_NS}:get-txt/meta.json",
            f"open://assets/modules/{_NS}:get-txt/meta.json",
            "open://assets/cache/abc.png",
            "get://assets/local/anything",
            "get://content/Halu/0001/0001",
        ):
            assert sec.check(tok, uri) is None, uri

    def test_other_zones_denied(self, root_token):
        tok = _token(root_token)
        sec = Session.current().get[SecurityComponent]()
        for uri in (
            "json://assets/plugins/other.org/urls.json",
            "open://assets/modules/other.org:get-txt/meta.json",
            f"json://assets/sources/{_NS}:other/constants.json",
            "open://assets/shared/x/y.bin",
            "get://security/tokens/query/all",
        ):
            assert sec.check(tok, uri) is not None, uri

    def test_modules_pattern_requires_colon_wildcard(self, root_token):
        """反例：把 ``:*`` 写丢就匹配不到模块 URI（回归守卫）。"""
        sec = Session.current().get[SecurityComponent]()
        wrong = sec.derive(
            root_token, [f"json://assets/modules/{_NS}/**"],
            kind=TokenKind.EPHEMERAL, name="t-wrong", ttl=60)
        assert sec.check(
            wrong,
            f"json://assets/modules/{_NS}:get-txt/meta.json") is not None
