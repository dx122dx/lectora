# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""sudugu 插件装配：manifest 与声明面。"""
from __future__ import annotations

import importlib.util
import json
import logging
import sys
import time
import types
from pathlib import Path

import pytest

from tests._paths import PLUGINS, ROOT
from lectora.components.content.vfs import VFS  # noqa: E402
from lectora.components.module import bundle as B  # noqa: E402
from lectora.utils.http import default_http  # noqa: E402
from tests.support import make_registry  # noqa: E402
from lectora.components.module.policy import RetryPolicy  # noqa: E402
from lectora.core.session import Session
from lectora.components.module.bundle import Bundle, BundleGroup  # noqa: E402
from lectora.facade import FacadeError
from lectora.components.module.context import ModuleContext, PluginContext  # noqa: E402
from lectora.components.module.module import Module  # noqa: E402
from lectora.components.pipeline.source import source_permissions  # noqa: E402
from lectora.components.resource.uri import Response

from tests.plugins.sudugu._sudugu_support import (  # noqa: F401
    BOOK_PAGE, CHAP_PAGE_1, CHAP_PAGE_2, CHAP_PAGE_2B, CHAP_PAGE_3, TXT_PAGE,
    _CN_NUM, _PLUG_DIR, _QUALIFIED, _SOURCE_PERMISSIONS,
    _book, _book_bundle, _cache_dir, _chapter_group, _chapters, _common,
    _ctx, _dir_group, _make_tmp, _toc, _txt, _txt_bytes, sdg_ctx,
)




# --------------------------------------------------------------------------- #
# 清单 / io 链
# --------------------------------------------------------------------------- #

class TestPluginWiring:
    def test_manifest_parseable(self):
        from lectora.components.catalog.kinds import SOURCE_KIND
        from lectora.components.module.kinds import MODULE_KIND
        from lectora.components.plugin.manifest import parse_manifest
        from lectora.components.plugin.root import PluginRoot
        m = parse_manifest(PluginRoot("sudugu", folder=_PLUG_DIR))
        assert m.id == "sudugu"
        assert m.api_version == 2
        raw = m.provides[MODULE_KIND.id.qualified]
        decls = MODULE_KIND.parse(raw, "provides")
        assert sorted(d.id for d in decls) == [
            "fill-chapters", "get-book", "get-txt", "split-txt"]
        # 书目一律在本地动态层：插件目录不带静态数据源声明
        assert SOURCE_KIND.id.qualified not in m.provides

    @pytest.mark.parametrize("key", ["get-book", "get-txt", "split-txt",
                                     "fill-chapters"])
    def test_module_ref_resolves(self, key):
        """``plugin.json`` 里的 ref 必须真能取到同名 Module。"""
        from lectora.components.module.kinds import MODULE_KIND
        from lectora.components.plugin.manifest import parse_manifest
        from lectora.components.plugin.root import PluginRoot
        m = parse_manifest(PluginRoot("sudugu", folder=_PLUG_DIR))
        raw = m.provides[MODULE_KIND.id.qualified]
        decl = next(d for d in MODULE_KIND.parse(raw, "provides")
                    if d.id == key)
        dotted, _, attr = decl.ref.partition(":")
        obj = getattr(PluginRoot("sudugu", folder=_PLUG_DIR)
                      .import_module(dotted), attr)
        assert isinstance(obj, Module)
        assert obj.manifest.id == key

    def test_io_chain(self):
        from lectora.components.module.pipeline import link_modules
        from lectora.components.module.registry import ModuleRegistry
        steps = [getattr(x, y) for x, y in (
            (_book, "GET_BOOK"), (_txt, "GET_TXT"),
            (_txt, "SPLIT_TXT"), (_chapters, "FILL_CHAPTERS"),
        )]
        steps.append(ModuleRegistry().get("update-library"))
        link_modules(steps)          # 不抛即通过

    def test_serial_only(self):
        """四个模块都声明串行 —— 并发抓取是最容易被判成爬虫的。"""
        for mod in (_book.GET_BOOK, _txt.GET_TXT, _txt.SPLIT_TXT,
                    _chapters.FILL_CHAPTERS):
            assert mod.manifest.parallel.exclusive is True
