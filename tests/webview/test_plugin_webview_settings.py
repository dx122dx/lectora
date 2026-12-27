# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""webview 宿主插件配置：默认值、范围校验与权限组校验。"""
from __future__ import annotations

import pytest

from tests.webview._webview_support import parse_settings  # pyright: ignore[reportAttributeAccessIssue]
from lectora.components.config import ConfigError


def test_defaults():
    s = parse_settings({})
    assert (s.host, s.port, s.output_dir) == ("127.0.0.1", 8000, "")
    assert s.auth.token_ttl == 86400
    assert s.auth.token_max_ttl == 2592000
    assert s.auth.cookie_days == 30
    assert s.auth.asking_code_length == 6
    assert s.auth.asking_code_shown is True
    assert set(s.auth.groups) >= {"manage", "content", "assets", "task-view"}


def test_values_override():
    s = parse_settings({
        "host": "0.0.0.0", "port": 9000, "output_dir": "out",
        "auth": {
            "token_ttl": 60, "token_max_ttl": 600, "cookie_days": 7,
            "asking_code": {"length": 0, "shown_in_console": False},
        },
    })
    assert (s.host, s.port, s.output_dir) == ("0.0.0.0", 9000, "out")
    assert s.auth.token_ttl == 60
    assert s.auth.token_max_ttl == 600
    assert s.auth.cookie_days == 7
    assert s.auth.asking_code_length == 0
    assert s.auth.asking_code_shown is False


@pytest.mark.parametrize("auth", [
    {"token_ttl": -1},
    {"token_max_ttl": -1},
    {"cookie_days": -1},
    {"asking_code": {"length": -1}},
    {"asking_code": {"length": 65}},
])
def test_out_of_range_rejected(auth):
    with pytest.raises(ConfigError):
        parse_settings({"auth": auth})


@pytest.mark.parametrize("groups", [
    [],
    {"x": {}},
    {"x": {"label": "x", "permission": [], "type": "required"}},
    {"x": {"label": "x", "permission": ["a"], "type": "bad"}},
])
def test_invalid_groups_rejected(groups):
    with pytest.raises(ConfigError):
        parse_settings({"auth": {"groups": groups}})


def test_max_ttl_cannot_be_less_than_ttl():
    with pytest.raises(ConfigError, match="不能小于"):
        parse_settings({"auth": {"token_ttl": 600, "token_max_ttl": 300}})


def test_custom_groups_replace_defaults():
    s = parse_settings({"auth": {"groups": {
        "read": {"label": "只读", "permission": ["get://content/**"],
                 "type": "required"},
    }}})
    assert list(s.auth.groups) == ["read"]
