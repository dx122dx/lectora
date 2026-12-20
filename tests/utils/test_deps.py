# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""``utils.deps`` 单元测试：requirements.txt 解析 + 版本检查。"""
from __future__ import annotations

import pytest

from lectora.utils.deps import check_requirements
from lectora.components.plugin.root import PluginRoot


def _root(tmp_path, req_text: str | None = None) -> PluginRoot:
    d = tmp_path / "plug"
    d.mkdir()
    if req_text is not None:
        (d / "requirements.txt").write_text(req_text, encoding="utf-8")
    return PluginRoot("plug", folder=d)


class TestCheckRequirements:
    def test_no_file(self, tmp_path):
        assert check_requirements(_root(tmp_path)) == []

    def test_empty(self, tmp_path):
        assert check_requirements(_root(tmp_path, "")) == []

    def test_comments_only(self, tmp_path):
        assert check_requirements(_root(tmp_path, "# comment\n\n")) == []

    def test_installed(self, tmp_path):
        # packaging 是项目依赖，一定装
        assert check_requirements(_root(tmp_path, "packaging\n")) == []

    def test_missing(self, tmp_path):
        out = check_requirements(_root(tmp_path, "no-such-pkg-xyzzy\n"))
        assert len(out) == 1
        assert "no-such-pkg-xyzzy" in out[0]
        assert "未安装" in out[0]

    def test_version_ok(self, tmp_path):
        assert check_requirements(_root(tmp_path, "packaging>=0.0.1\n")) == []

    def test_version_bad(self, tmp_path):
        out = check_requirements(_root(tmp_path, "packaging>=9999\n"))
        assert len(out) == 1
        assert "packaging" in out[0]

    def test_dash_options_skipped(self, tmp_path):
        assert check_requirements(
            _root(tmp_path, "-r other.txt\n--index-url http://x\n")
        ) == []

    def test_invalid_requirement(self, tmp_path):
        out = check_requirements(_root(tmp_path, "!!!bad\n"))
        assert len(out) == 1
        assert "语法错误" in out[0]

    def test_multiple_errors(self, tmp_path):
        out = check_requirements(
            _root(tmp_path, "no-such-a\nno-such-b\n"))
        assert len(out) == 2

    def test_comment_lines_skipped(self, tmp_path):
        text = "# top\npackaging  # inline\n# bottom\n"
        # 注意 "packaging  # inline" 会被 packaging 解析为带 # comment 的合法需求
        out = check_requirements(_root(tmp_path, text))
        # packaging 已装 → 无错误
        assert out == []