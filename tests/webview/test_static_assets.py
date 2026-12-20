# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""静态资源版本化与模块 import map 生成（纯函数单测，不需要起服务）。"""
from __future__ import annotations

import json

from lectora.webview import static_assets as SA


class TestVersioning:
    def _tmp_static(self, tmp_path, monkeypatch):
        (tmp_path / "app" / "kernel").mkdir(parents=True)
        (tmp_path / "style.css").write_text("body{}", encoding="utf-8")
        (tmp_path / "app" / "main.js").write_text("", encoding="utf-8")
        (tmp_path / "app" / "kernel" / "dom.js").write_text("", encoding="utf-8")
        monkeypatch.setattr(SA, "_STATIC_DIR", tmp_path)
        return tmp_path

    def test_nested_ref_is_versioned(self, tmp_path, monkeypatch):
        self._tmp_static(tmp_path, monkeypatch)
        v = (tmp_path / "app" / "main.js").stat().st_mtime_ns
        out = SA._versioned_index("<script src=\"/static/app/main.js\"></script>")
        assert f"/static/app/main.js?v={v}" in out

    def test_missing_ref_unchanged(self, tmp_path, monkeypatch):
        self._tmp_static(tmp_path, monkeypatch)
        assert "/static/nope.js" in SA._versioned_index("/static/nope.js")

    def test_import_map_placeholder_replaced_with_all_modules(
            self, tmp_path, monkeypatch):
        self._tmp_static(tmp_path, monkeypatch)
        out = SA._versioned_index("<script>__LECTORA_IMPORT_MAP__</script>")
        assert "__LECTORA_IMPORT_MAP__" not in out
        imports = json.loads(out[len("<script>"):-len("</script>")])["imports"]
        assert set(imports) == {"app/main.js", "app/kernel/dom.js"}
        for rel, url in imports.items():
            v = (tmp_path / rel).stat().st_mtime_ns
            assert url == f"/static/{rel}?v={v}"
            assert url.count("?v=") == 1

    def test_import_map_script_escapes_closing_tag(self, tmp_path, monkeypatch):
        self._tmp_static(tmp_path, monkeypatch)
        monkeypatch.setattr(SA, "_module_import_map", lambda: {"a": "</script>"})
        assert "</script>" not in SA._import_map_script()
