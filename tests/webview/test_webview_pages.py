# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""前端整页应用贡献（``lectora.webview:page``）与页面资产读取。"""
from __future__ import annotations

import json

import pytest

from lectora.components.contribution.component import ContributionsComponent
from lectora.components.paths.component import PathsComponent
from lectora.components.plugin.component import (PluginRegistryComponent,
                                                 PluginViewComponent)
from lectora.utils.identifier import IdentifierError

PID = "z.demo"


def _write_plugin(session, pages, *, files: dict[str, str] | None = None
                  ) -> str:
    paths = session.get[PathsComponent]()
    folder = paths.plugin_code_dir / PID
    (folder / "ui").mkdir(parents=True, exist_ok=True)
    (folder / "ui" / "pages.json").write_text(
        json.dumps(pages, ensure_ascii=False), encoding="utf-8")
    for rel, text in (files or {}).items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    (folder / "plugin.json").write_text(json.dumps({
        "id": PID, "version": "1.0.0", "api_version": 2,
        "requires": {"lectora.webview": ">=1.0.0"},
        "provides": {"lectora.webview:page": ["ui/pages.json"]},
    }, ensure_ascii=False), encoding="utf-8")
    view = session.get[PluginViewComponent]()
    info = next(i for i in view.infos() if i.id == PID)
    view.mark_trusted(info)
    return PID


def _page(**extra):
    data = {
        "id": "reader", "title": "阅读", "assets": "web/dist",
        "entry": "index.html", "order": 10,
        "permissions": ["library://content/**"],
    }
    data.update(extra)
    return data


def _pages_module(session):
    reg = session.get[PluginRegistryComponent]()
    return reg.roots["lectora.webview"].import_module("webview.pages")


def test_pages_contributed_as_typed_specs(session):
    pid = _write_plugin(session, [_page()],
                        files={"web/dist/index.html": "<h1>reader</h1>"})
    reg = session.get[PluginRegistryComponent]()
    assert reg.status[pid] == "ok"
    pages_mod = _pages_module(session)
    contributions = session.get[ContributionsComponent]()
    demo_pages = [c for c in contributions.list(pages_mod.PAGE_KIND.id)
                  if c.ident.namespace == pid]
    assert [c.ident.qualified for c in demo_pages] == [f"{pid}:reader"]
    page = demo_pages[0].data
    assert isinstance(page, pages_mod.PageSpec)
    assert (page.assets, page.entry, page.order) == (
        "web/dist", "index.html", 10)
    assert page.permissions == ("library://content/**",)


def test_read_page_asset_within_declared_assets(session):
    pid = _write_plugin(session, [_page()], files={
        "web/dist/index.html": "<h1>reader</h1>",
        "web/dist/assets/app.js": "console.log(1)",
        "secret.txt": "not exposed",
    })
    pages_mod = _pages_module(session)
    session.get[PluginRegistryComponent]()
    read = pages_mod.read_page_asset
    assert read(session, f"{pid}:reader") == b"<h1>reader</h1>"
    assert read(session, f"{pid}:reader", "assets/app.js") == b"console.log(1)"
    with pytest.raises(ValueError):
        read(session, f"{pid}:reader", "../secret.txt")
    with pytest.raises(ValueError):
        read(session, f"{pid}:reader", "/secret.txt")
    with pytest.raises(FileNotFoundError):
        read(session, f"{pid}:reader", "missing.js")
    with pytest.raises(IdentifierError):
        read(session, f"{pid}:ghost")


def test_read_page_asset_rejects_symlink_escape(session, tmp_path):
    pid = _write_plugin(session, [_page()], files={
        "web/dist/index.html": "<h1>reader</h1>",
    })
    secret = tmp_path / "outside-secret.txt"
    secret.write_text("not exposed", encoding="utf-8")
    plugin_dir = session.get[PathsComponent]().plugin_code_dir / PID
    link = plugin_dir / "web" / "dist" / "leak.txt"
    try:
        link.symlink_to(secret)
    except OSError:
        pytest.skip("当前环境无法创建符号链接")
    pages_mod = _pages_module(session)
    session.get[PluginRegistryComponent]()
    with pytest.raises(PermissionError):
        pages_mod.read_page_asset(session, f"{pid}:reader", "leak.txt")


def test_duplicate_page_id_fails_activation(session):
    pid = _write_plugin(session, [_page(), _page()])
    reg = session.get[PluginRegistryComponent]()
    pages_mod = _pages_module(session)
    contributions = session.get[ContributionsComponent]()
    assert "重复" in reg.status[pid]
    assert pid not in reg.manifests
    assert not any(c.ident.namespace == pid
                   for c in contributions.list(pages_mod.PAGE_KIND.id))


@pytest.mark.parametrize("page,bad", [
    (_page(assets="../outside"), "相对路径"),
    (_page(assets="/abs"), "相对路径"),
    (_page(entry="../index.html"), "相对路径"),
    (_page(assets=""), "相对路径"),
])
def test_invalid_page_assets_rejected(session, page, bad):
    pid = _write_plugin(session, [page])
    reg = session.get[PluginRegistryComponent]()
    assert bad in reg.status[pid]
    assert pid not in reg.manifests


def test_permissions_must_be_list(session):
    pid = _write_plugin(session, [_page(permissions="get://x/**")])
    reg = session.get[PluginRegistryComponent]()
    assert "必须是数组" in reg.status[pid]
    assert pid not in reg.manifests


@pytest.mark.parametrize("perms", [[123], ["get://x/**", ""],
                                    ["!get://x/**"]])
def test_permissions_items_validated(session, perms):
    pid = _write_plugin(session, [_page(permissions=perms)])
    reg = session.get[PluginRegistryComponent]()
    assert pid not in reg.manifests
    assert "permissions" in reg.status[pid]
