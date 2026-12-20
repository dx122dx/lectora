# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""构建后静态首页读取与失败回退。"""
from __future__ import annotations

from lectora.webview import static_assets as SA


def test_index_page_returns_built_html(tmp_path, monkeypatch):
    html = (
        '<!DOCTYPE html><html><head>'
        '<script type="module" src="/static/assets/index-abc.js"></script>'
        '<link rel="stylesheet" href="/static/assets/index-def.css">'
        '</head><body><div id="root"></div></body></html>'
    )
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    monkeypatch.setattr(SA, "_STATIC_DIR", tmp_path)

    assert SA._index_page() == html


def test_missing_index_returns_readable_error_page(tmp_path, monkeypatch):
    monkeypatch.setattr(SA, "_STATIC_DIR", tmp_path / "missing")

    page = SA._index_page()
    assert page.startswith("<!DOCTYPE html>")
    assert "静态资源缺失" in page


def test_undecodable_index_returns_readable_error_page(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_bytes(b"\xff\xfe\x00bad")
    monkeypatch.setattr(SA, "_STATIC_DIR", tmp_path)

    page = SA._index_page()
    assert page.startswith("<!DOCTYPE html>")
    assert "静态资源读取失败" in page
