# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""sudugu scripts：脚本注册、加书、清缓存、站点与限流。"""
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
# 加书脚本（框架内脚本：经插件加载口径取，不再按文件路径 exec）
# --------------------------------------------------------------------------- #

def _script_modules():
    """按**插件加载口径**取本插件的脚本模块（共享实现 + 两个入口）。

    顺带就是「跨顶层包共享模块对象」的现场验证：``scripts.books`` 里的
    ``from modules import book`` 拿到的必须与 ref 直取同一份（见 plugin/root.py）。
    """
    from lectora.components.plugin.root import PluginRoot

    root = PluginRoot("sudugu", folder=_PLUG_DIR)
    return root, root.import_module("scripts.books"), \
        root.import_module("scripts.add_book"), \
        root.import_module("scripts.clear_cache")


_ROOT, _books, _add_book, _clear_cache = _script_modules()


class _FakeAssets:
    """``ctx.reader.assets`` 的替身：记录调用并按 ``ok`` 决定成功 / 抛错。"""

    def __init__(self, owner: "_FakeCtx") -> None:
        self._owner = owner

    def delete(self, path, *, recursive: bool = False):
        owner = self._owner
        owner.sent.append(
            ("delete", path, {"recursive": "1"} if recursive else {}))
        if not owner._ok:
            raise FacadeError.from_response(Response.fail(
                str((owner._data or {}).get("code") or "internal"),
                str((owner._data or {}).get("message") or "")))
        return owner._data


class _FakeReader:
    """``ctx.reader`` 的替身（脚本只用到 assets 子域）。"""

    def __init__(self, owner: "_FakeCtx") -> None:
        self.assets = _FakeAssets(owner)


class _FakeLog:
    """``ctx.log`` 的替身：按级别收到什么就记什么（级别本身不参与断言）。"""

    def __init__(self, sink: list) -> None:
        self._sink = sink

    def debug(self, message: str) -> None:
        self._sink.append(message)

    def info(self, message: str) -> None:
        self._sink.append(message)

    def warning(self, message: str) -> None:
        self._sink.append(message)

    def error(self, message: str) -> None:
        self._sink.append(message)


class _FakeCtx:
    """脚本上下文替身：只记录 ``contribute`` / ``reader.assets``。

    默认 ``title_fetch=False``：这些用例不该联网（要书名就 monkeypatch
    ``books.fetch_title``）。
    """

    def __init__(self, *, ok: bool = True, data=None, settings=None) -> None:
        self.plugin = _books.NS
        self.settings = {"title_fetch": False, **(settings or {})}
        self.contrib: list = []
        self.sent: list = []
        self.logs: list = []
        self._ok = ok
        self._data = {"removed": 3} if data is None else data
        self.reader = _FakeReader(self)
        self.log = _FakeLog(self.logs)

    def contribute(self, kind, ident, data, *, description=""):
        self.contrib.append((kind, str(ident), dict(data)))
        return {"id": f"{self.plugin}:{ident}", "name": "",
                "replaced": False}


class TestScriptRegistration:
    """脚本注册点整条链：声明 → 类别表展开 → PluginScript（两个脚本各管一件事）。"""

    @staticmethod
    def _expand(name: str):
        from lectora.components.plugin.declarations import \
            PluginContributionSource
        from lectora.components.plugin.manifest import parse_manifest
        from lectora.components.plugin.root import PluginRoot
        from lectora.components.plugin.script_kind import SCRIPT_KIND

        root = PluginRoot("sudugu", folder=_PLUG_DIR)
        raw = parse_manifest(root).provides[SCRIPT_KIND.id.qualified]
        decls = SCRIPT_KIND.parse(raw, "provides.lectora:script")
        decl = next(d for d in decls if d.id == name)
        (c,) = SCRIPT_KIND.expand(
            decl, PluginContributionSource(root), "sudugu")
        return decl, c

    def test_add_book_declared(self):
        decl, c = self._expand("add-book")
        assert decl.ref == "scripts.add_book:SCRIPT"
        assert c.ident.qualified == "sudugu:add-book"
        assert c.description and c.data.manifest.usage
        # 最小权限：只声明它真正用的那一条（写自己 ns 的动态层）
        assert c.data.manifest.resolve_uri_permissions("sudugu") == (
            "get://contribution/dynamic/new/source/sudugu/*",)

    def test_clear_cache_declared(self):
        decl, c = self._expand("clear-cache")
        assert decl.ref == "scripts.clear_cache:SCRIPT"
        assert c.ident.qualified == "sudugu:clear-cache"
        assert c.data.manifest.resolve_uri_permissions("sudugu") == (
            "delete://assets/modules/sudugu:get-txt/cache/**",)

    def test_permissions_do_not_overlap(self):
        """名字与功能严格对应：加书不能删缓存，清缓存也写不了条目。"""
        a = set(self._expand("add-book")[1].data.manifest.uri_permissions)
        b = set(self._expand("clear-cache")[1].data.manifest.uri_permissions)
        assert not a & b

    def test_human_names_present(self):
        """模块与脚本都补了人读名（展示层缺省回落 id，但别再依赖回落）。"""
        from lectora.components.module.kinds import MODULE_KIND
        from lectora.components.module.registry import ModuleRegistry
        from lectora.components.plugin.declarations import \
            PluginContributionSource
        from lectora.components.plugin.manifest import parse_manifest
        from lectora.components.plugin.root import PluginRoot
        from lectora.components.plugin.script_kind import SCRIPT_KIND

        registry = ModuleRegistry()
        assert [n for n in registry.list_builtin()
                if not registry.get(n).manifest.name] == []
        root = PluginRoot("sudugu", folder=_PLUG_DIR)
        m = parse_manifest(root)
        source = PluginContributionSource(root)
        for kind in (MODULE_KIND, SCRIPT_KIND):
            raw = m.provides[kind.id.qualified]
            for decl in kind.parse(raw, f"provides.{kind.id.qualified}"):
                (c,) = kind.expand(decl, source, "sudugu")
                assert c.data.manifest.name, f"{kind.id} {decl.id} 缺人读名"

    def test_cross_top_package_shared(self):
        """``scripts.books`` 里的 ``modules.*`` 与 ref 直取是同一份。"""
        assert _books._book is _ROOT.import_module("modules.book")
        assert _books._common is _ROOT.import_module("modules.common")


class TestKnobs:
    """请求类旋钮走**插件配置**（``plugins config set`` / ``-cplugin:``），不堆 flag。"""

    def test_defaults(self):
        assert _books.knobs({}) == _books.DEFAULTS

    def test_override(self):
        got = _books.knobs({"min_interval": "2.5", "jitter": 1,
                            "title_fetch": "false", "html_fallback": False})
        assert got["min_interval"] == 2.5
        assert got["jitter"] == 1.0
        assert got["title_fetch"] is False
        assert got["html_fallback"] is False

    def test_string_false_is_false(self):
        """字符串 ``"false"`` 不能因为 ``bool("false")`` 而变 True。"""
        assert _books.knobs({"html_fallback": "false"})["html_fallback"] \
            is False

    def test_bad_value_falls_back(self, capsys):
        got = _books.knobs({"min_interval": "abc", "title_fetch": "maybe"})
        assert got["min_interval"] == 2.0
        assert got["title_fetch"] is True
        assert "无效" in capsys.readouterr().out


class TestAddBook:
    def test_build_source_offline(self):
        entry = _books.build_source("51", title=None)
        assert entry["id"] == "sudugu-51"      # 标识
        assert entry["name"] == "51"            # 人读名：没抓到书名 → 兜底 book_id
        assert entry["path"] == "Sudugu/51/"
        assert entry["parallel"] is False
        assert [s.get("module") if isinstance(s, dict) else s
                for s in entry["pipeline"]] == [
            "sudugu:get-book", "sudugu:get-txt",
            "sudugu:split-txt", "sudugu:fill-chapters",
            "lectora:update-library"]
        assert entry["pipeline"][0]["params"]["book_id"] == "51"

    def test_path_uses_book_id_not_title(self):
        """落库目录用 **book_id**：书名会变、还可能是保留名 / 超长串；
        id 稳定且天然安全（同一本书重加一次仍落在同一目录）。"""
        entry = _books.build_source("51", title="测试书/外传")
        assert entry["id"] == "sudugu-51"
        assert entry["name"] == "测试书/外传"    # 人读名 = 书名（原样，不清洗）
        assert entry["path"] == "Sudugu/51/"
        assert entry["description"] == "速读谷：测试书/外传"

    def test_force_flag(self):
        entry = _books.build_source("51", force=True)
        assert entry["pipeline"][1]["params"].get("force") is True

    def test_cache_rel(self):
        assert _books.cache_rel("51") == (
            "modules/sudugu:get-txt/cache/51")

    def test_run_contributes_source(self):
        """加书经 ``ctx.contribute``（= 贡献 URI），只读声明、不自己拼路径。"""
        ctx = _FakeCtx()
        assert _add_book.run(ctx, ["51"]) == 0
        assert ctx.sent == []                       # 加书不发 URI
        (kind, ident, data), = ctx.contrib
        assert (kind, ident) == ("source", "sudugu-51")
        assert data["path"] == "Sudugu/51/"
        assert [s.get("module") if isinstance(s, dict) else s
                for s in data["pipeline"]] == [
            "sudugu:get-book", "sudugu:get-txt",
            "sudugu:split-txt", "sudugu:fill-chapters",
            "lectora:update-library"]

    def test_run_positional_url(self):
        """位置参数收完整 URL（自动识别 book_id）。"""
        ctx = _FakeCtx()
        assert _add_book.run(ctx, ["https://www.suduguu.com/51/"]) == 0
        assert ctx.contrib[0][1] == "sudugu-51"

    def test_run_honours_name_and_path(self):
        ctx = _FakeCtx()
        _add_book.run(ctx, ["51", "--name", "other", "--path", "X/Y/"])
        (_, ident, data), = ctx.contrib
        assert ident == "other"
        assert data["path"] == "X/Y/"

    def test_run_requires_book(self):
        with pytest.raises(SystemExit) as e:
            _add_book.run(_FakeCtx(), [])
        assert int(e.value.code or 0) == 2

    def test_run_fetches_title_when_enabled(self, monkeypatch, capsys):
        """``title_fetch=true``（缺省）才联网取书名；``--dry-run`` 不落盘。"""
        monkeypatch.setattr(_books, "fetch_title", lambda *_a, **_k: "测试书")
        ctx = _FakeCtx(settings={"title_fetch": True})
        assert _add_book.run(ctx, ["51", "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert "速读谷：测试书" in out
        assert "Sudugu/51/" in out
        assert "contributions.json" in out
        assert ctx.contrib == []

    def test_run_reports_replaced(self, capsys):
        class _Replaced(_FakeCtx):
            def contribute(self, kind, ident, data, *, description=""):
                self.contrib.append((kind, str(ident), dict(data)))
                return {"id": f"{self.plugin}:{ident}", "name": "",
                        "replaced": True}

        assert _add_book.run(_Replaced(), ["51"]) == 0
        assert "覆盖" in capsys.readouterr().out


class TestClearCache:
    """清缓存是**独立脚本**（名字与功能严格对应）。"""

    def test_uses_delete_uri(self):
        ctx = _FakeCtx()
        assert _clear_cache.run(ctx, ["51"]) == 0
        assert ctx.sent == [("delete",
                             "modules/sudugu:get-txt/cache/51",
                             {"recursive": "1"})]

    def test_accepts_url(self):
        ctx = _FakeCtx()
        _clear_cache.run(ctx, ["https://www.suduguu.com/51/"])
        assert ctx.sent[0][1].endswith("/cache/51")

    def test_requires_book(self):
        with pytest.raises(SystemExit):
            _clear_cache.run(_FakeCtx(), [])

    def test_missing_exits_1(self, capsys):
        """没东西可清 → 退出码 1（与旧脚本一致）。"""
        ctx = _FakeCtx(ok=False, data={"code": "not_found",
                                       "message": "文件不存在"})
        assert _clear_cache.run(ctx, ["51"]) == 1
        assert "没有可清空的缓存" in capsys.readouterr().out

    def test_error_goes_to_log(self):
        ctx = _FakeCtx(ok=False, data={"code": "malformed",
                                       "message": "需要 recursive"})
        assert _clear_cache.run(ctx, ["51"]) == 1
        assert any("清缓存失败" in m for m in ctx.logs)


# --------------------------------------------------------------------------- #
# 网络层（file:// 打底，不联网）
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# SiteResolver：域名候选 / 自愈 / 缓存
# --------------------------------------------------------------------------- #

class TestSiteResolver:
    def test_candidates_order(self, tmp_path, sdg_ctx, monkeypatch):
        """候选顺序：生效域名、配置、缓存、默认（去重保序）。"""
        monkeypatch.setattr(_common, "load_known_urls",
                            lambda ctx: ["https://cached.example"])
        monkeypatch.setattr(sdg_ctx, "settings",
                            {"base_url": "https://cfg.example/"})
        r = _common.SiteResolver(sdg_ctx)
        assert r.origins() == ["https://cfg.example",
                               "https://cached.example", _common.BASE_URL]
        r.adopt("https://start.example/")
        assert r.origins()[0] == "https://start.example"

    def test_final_origin_adopted_and_cached(self, tmp_path, monkeypatch,
                                             sdg_ctx):
        """终点 origin 与起点不同 → 纠正生效域名 + 记日志 + 写回网址缓存。"""
        logs: list[str] = []
        monkeypatch.setattr(sdg_ctx, "log", _FakeLog(logs))

        def _fake(url, **_kw):
            return b"<html/>", "https://new.example/51/"

        monkeypatch.setattr(_common, "fetch_page", _fake)
        r = _common.SiteResolver(sdg_ctx)
        r.page("/51/")
        assert r.base == "https://new.example"
        assert any("域名已纠正" in m for m in logs)
        assert _common.load_known_urls(sdg_ctx)[0] == "https://new.example"

    def test_same_origin_is_quiet(self, tmp_path, monkeypatch, sdg_ctx):
        """起点即终点（无需纠正）→ 不产生纠正日志。"""
        logs: list[str] = []
        monkeypatch.setattr(sdg_ctx, "log", _FakeLog(logs))

        def _fake(url, **_kw):
            return b"<html/>", url

        monkeypatch.setattr(_common, "fetch_page", _fake)
        r = _common.SiteResolver(sdg_ctx)
        r.page("/51/")
        assert r.base == _common.BASE_URL
        assert not any("纠正" in m for m in logs)

    def test_falls_back_to_next_candidate(self, tmp_path, monkeypatch,
                                          sdg_ctx):
        """首个候选致命失败 → 换下一个候选；命中的被记住。"""
        tried: list[str] = []

        def _fake(url, **_kw):
            tried.append(url)
            if "bad.example" in url:
                raise _common.FetchError("HTTP 404")
            return b"<html/>", url

        monkeypatch.setattr(_common, "fetch_page", _fake)
        r = _common.SiteResolver(sdg_ctx)
        r.adopt("https://bad.example")
        r.page("/51/")
        assert tried[0].startswith("https://bad.example")
        assert tried[1].startswith(_common.BASE_URL)
        assert r.base == _common.BASE_URL

    def test_all_candidates_fail_lists_tried(self, tmp_path, monkeypatch,
                                             sdg_ctx):
        def _boom(url, **_kw):
            raise _common.FetchError("HTTP 404")

        monkeypatch.setattr(_common, "fetch_page", _boom)
        r = _common.SiteResolver(sdg_ctx)
        with pytest.raises(_common.FetchError) as ei:
            r.page("/51/")
        assert "所有候选域名都失败" in str(ei.value)
        assert "/51/" in str(ei.value)

    def test_urls_cache_roundtrip(self, tmp_path, sdg_ctx):
        """plugin assets 的 urls 缓存：写后读回（去重、保序）。"""
        _common.save_known_urls(sdg_ctx, ["https://a.example",
                                          "https://b.example"])
        assert _common.load_known_urls(sdg_ctx) == ["https://a.example",
                                                    "https://b.example"]


class TestThrottle:
    def test_min_interval_respected(self):
        _common.reset_throttle()
        url = "https://www.sudugu/x"
        _common.throttle(url, min_interval=0.25, jitter=0.0)
        t0 = time.monotonic()
        _common.throttle(url, min_interval=0.25, jitter=0.0)
        assert (time.monotonic() - t0) >= 0.2
        _common.reset_throttle()

    def test_different_hosts_independent(self):
        _common.reset_throttle()
        _common.throttle("https://a.example/x", min_interval=0.3, jitter=0.0)
        t0 = time.monotonic()
        _common.throttle("https://b.example/x", min_interval=0.3, jitter=0.0)
        assert (time.monotonic() - t0) < 0.2
        _common.reset_throttle()


class TestStreamToFile:
    def test_stream_to_open_handle_truncates_first(self, tmp_path):
        """dest 是可写流（URI 句柄形态）：先清空再写，且不由 helper 关闭。"""
        src = tmp_path / "raw.bin"
        payload = b"abc" * 1000
        src.write_bytes(payload)
        dest = tmp_path / "out.bin"
        dest.write_bytes(b"stale" * 100)         # 旧内容更长
        with open(dest, "wb+") as fh:
            got = _common.stream_to_file(
                src.as_uri(), fh, policy=RetryPolicy(max_times=1, delay=0.0))
            assert not fh.closed                   # helper 不关闭调用方的流
        assert got == len(payload)
        assert dest.read_bytes() == payload

    def test_missing_source_raises_fetch_error(self, tmp_path):
        with pytest.raises(_common.FetchError):
            _common.fetch_bytes(
                (tmp_path / "nope.bin").as_uri(),
                policy=RetryPolicy(max_times=1, delay=0.0))


# --------------------------------------------------------------------------- #
# 经 run_steps（插件收窄视图）跑真实插件模块（回归）
# --------------------------------------------------------------------------- #

class TestRunStepsWithPluginModule:
    def test_get_txt_runs_under_plugin_view(self, tmp_path, monkeypatch,
                                          sdg_ctx):
        from lectora.components.module.policy import ParallelPolicy
        from lectora.components.module.module import Module, ModuleManifest
        from lectora.components.pipeline.steps import run_steps

        def _fake(url, dest, **_kw):
            dest.write(b"x" * 4096)
            return 4096

        monkeypatch.setattr(_common, "stream_to_file", _fake)
        src = _txt.GET_TXT
        mod = Module(
            manifest=ModuleManifest(id=src.manifest.id,
                                    io=dict(src.manifest.io),
                                    namespace="sudugu",
                                    parallel=src.manifest.parallel),
            run=src.run)
        checks: dict = {}

        def _finish(bundle, ctx):
            # 下一步接手时上一步的临时目录会被回收，断言只能在这里做
            data = bundle.data
            checks["directory"] = isinstance(data, Path)
            checks["meta"] = (isinstance(data, Path)
                              and (data / "meta.json").is_file())
            return Bundle(meta={"kind": "lectora:done"})

        finish = Module(
            manifest=ModuleManifest(id="finish", io={},
                                    parallel=ParallelPolicy(mode="raw")),
            run=_finish)
        run_steps([(mod, {}), (finish, {})], sdg_ctx,
                  initial=_book_bundle(n_parts=1, toc_len=3))
        assert checks == {"directory": True, "meta": True}


