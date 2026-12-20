# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件脚本模型：声明展开 / 受限上下文 / 最小权限 token。

三件事：

- **占位符替换**是全仓唯一实现，模块与脚本共用同一套授权口径；
- **上下文 fail-closed**：未列出的属性访问即 ``AttributeError``；
- **token 最小权限**：只给声明里要的那几条，父 token 覆盖不到的**收窄**而不是
  放大；空声明 = 空权限（不静默给全权）。
"""
from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, cast

import pytest

from tests.support import make_config
from tests.support import make_session_from
from lectora.components.cli.parser import build_parser
from lectora.cli._reserved import extract_reserved
from lectora.components.cli.commands.scripts import _script_argv
from lectora.components.config import AppConfig, ConfigError
from lectora.utils.identifier import Identifier
from lectora.components.module.policy import ParallelPolicy
from lectora.core.session import Session, session_scope
from lectora.components.module.module import ModuleManifest
from lectora.utils.permissions import resolve_placeholders
from lectora.components.plugin.contribution import KIND_SCRIPT, KIND_SOURCE
from lectora.components.plugin.kinds import KIND_SPECS, parse_provides
from lectora.components.plugin.script import (PluginScript, ScriptContext, ScriptManifest,
                               derive_script_token)
from lectora.components.plugin.settings import PluginSettingsStore
from lectora.facade import Facade
from lectora.components.security import TokenKind
from lectora.components.security.component import _ROOT_TOKEN_ATTR  # noqa: PLC2701
from tests._paths import ROOT
from lectora.components.paths.component import PathsComponent
from lectora.components.security.component import SecurityComponent
from lectora.components.resource.component import UriRegistryComponent


def _script(**kw) -> PluginScript:
    kw.setdefault("id", "add-book")
    return PluginScript(manifest=ScriptManifest(**kw),
                        run=lambda ctx, argv: 0)


class _FakeFacade:
    """身份替身：``ScriptContext`` 只把 ``reader`` 原样透出。"""


@pytest.fixture
def sec():
    """默认 SecurityManager 单例（装配 security 时 ROOT 已被取走）。"""
    yield Session.current().get[SecurityComponent]()


@pytest.fixture
def root(sec):
    """Session 持有的 ROOT（SecurityComponent 装配时取走）。"""
    token = getattr(Session.current(), _ROOT_TOKEN_ATTR)
    assert token is not None
    return token


# --------------------------------------------------------------------------- #
# 占位符替换（唯一实现）
# --------------------------------------------------------------------------- #

class TestResolvePlaceholders:
    def test_substitutes_ns_and_name(self):
        assert resolve_placeholders(
            ("get://assets/sources/{ns}:{name}/**",), "plug", "book") == (
            "get://assets/sources/plug:book/**",)

    def test_empty_ns_falls_back_to_builtin(self):
        assert resolve_placeholders(("get://assets/{ns}/**",), "", "") == (
            "get://assets/builtin/**",)

    def test_name_placeholder_dropped_when_name_empty(self):
        assert resolve_placeholders(("get://assets/sources/{ns}:{name}/**",
                                     "get://content/**"), "plug", "") == (
            "get://content/**",)

    def test_bad_placeholder_dropped(self):
        assert resolve_placeholders(("get://assets/{oops}/**",
                                     "get://content/**"), "plug", "x") == (
            "get://content/**",)

    def test_empty_patterns(self):
        assert resolve_placeholders((), "plug", "x") == ()

    def test_module_manifest_delegates(self):
        """模块侧的行为逐条不变。"""
        m = ModuleManifest(id="mod", io={},
                           parallel=ParallelPolicy(mode="raw"),
                           uri_permissions=(
                               "get://assets/sources/{ns}:{name}/**",
                               "get://assets/sources/{ns}:{name}/missing-{oops}/**",
                               "get://content/**",
                           ))
        assert m.resolve_uri_permissions("plug", "book") == (
            "get://assets/sources/plug:book/**",
            "get://content/**",
        )
        assert m.resolve_uri_permissions("", "") == ("get://content/**",)


class TestScriptManifest:
    def test_resolves_like_module(self):
        m = ScriptManifest(id="add-book",
                           uri_permissions=("get://assets/sources/{ns}:{name}/**",
                                            "get://content/**"))
        assert m.resolve_uri_permissions("plug", "add-book") == (
            "get://assets/sources/plug:add-book/**", "get://content/**")

    def test_defaults(self):
        m = ScriptManifest(id="s")
        assert (m.description, m.usage, m.uri_permissions) == ("", "", ())


# --------------------------------------------------------------------------- #
# 声明展开（类别表）
# --------------------------------------------------------------------------- #

_SCRIPT_CODE = (
    "from lectora.components.plugin.script import PluginScript, ScriptManifest\n"
    "SCRIPT = PluginScript(\n"
    "    manifest=ScriptManifest('add-book', description='代码里的描述',\n"
    "                            usage='代码里的用法',\n"
    "                            uri_permissions=('get://assets/**',)),\n"
    "    run=lambda ctx, argv: 0,\n"
    ")\n"
)


def _plugin_root(tmp_path: Path, code: str = _SCRIPT_CODE) -> Path:
    folder = tmp_path / "plug"
    (folder / "scripts").mkdir(parents=True, exist_ok=True)
    (folder / "scripts" / "add.py").write_text(code, encoding="utf-8")
    return folder


def _expand(tmp_path: Path, decl_raw: dict, *, code: str = _SCRIPT_CODE):
    decls = parse_provides({"scripts": decl_raw}, where="provides")
    assert len(decls) == 1
    from lectora.components.plugin.root import PluginRoot
    return KIND_SPECS[KIND_SCRIPT].expand(decls[0],
                                        PluginRoot("plug",
                                                   folder=_plugin_root(
                                                       tmp_path, code)),
                                        "plug")


class TestExpandScript:
    def test_shorthand(self, tmp_path):
        (c,) = _expand(tmp_path, {"add-book": "scripts.add:SCRIPT"})
        assert c.kind == KIND_SCRIPT
        assert c.ident == Identifier("plug", "add-book")
        assert c.source == "plugin:plug"
        assert isinstance(c.data, PluginScript)
        # 声明里没写 → 用代码里的缺省值
        assert c.description == "代码里的描述"
        assert c.data.manifest.usage == "代码里的用法"

    def test_declaration_overrides_python_side(self, tmp_path):
        (c,) = _expand(tmp_path, {"add-book": {
            "ref": "scripts.add:SCRIPT",
            "description": "声明里的描述",
            "usage": "plug:add-book --url X",
            "uri_permissions": ["get://assets/**", "open://assets/**"],
        }})
        assert c.description == "声明里的描述"
        assert c.data.manifest.usage == "plug:add-book --url X"
        assert c.data.manifest.uri_permissions == ("get://assets/**",
                                                  "open://assets/**")

    def test_not_a_script(self, tmp_path):
        code = "SCRIPT = 42\n"
        with pytest.raises(RuntimeError, match="不是 PluginScript 实例"):
            _expand(tmp_path, {"add-book": "scripts.add:SCRIPT"}, code=code)

    def test_name_mismatch(self, tmp_path):
        with pytest.raises(RuntimeError, match="不一致"):
            _expand(tmp_path, {"other": "scripts.add:SCRIPT"})

    def test_bad_uri_permissions_type(self, tmp_path):
        with pytest.raises(ConfigError, match="必须是数组"):
            _expand(tmp_path, {"add-book": {
                "ref": "scripts.add:SCRIPT",
                "uri_permissions": "get://assets/**"}})

    def test_import_failure_is_reported(self, tmp_path):
        with pytest.raises(RuntimeError, match="import"):
            _expand(tmp_path, {"add-book": "scripts.nope:SCRIPT"})


# --------------------------------------------------------------------------- #
# 上下文：只暴露列出的能力
# --------------------------------------------------------------------------- #

class TestScriptContext:
    @staticmethod
    def _ctx(*, facade: Any = None, settings=None) -> ScriptContext:
        return ScriptContext(reader=cast(Any, facade or _FakeFacade()),
                             ident=Identifier("plug", "add-book"),
                             settings=settings)

    def test_exposed_capabilities(self):
        facade = _FakeFacade()
        ctx = self._ctx(facade=facade, settings={"base_url": "u"})
        assert ctx.reader is facade
        assert ctx.plugin == "plug"
        assert ctx.name == "add-book"
        assert ctx.ident == Identifier("plug", "add-book")
        assert isinstance(ctx.log, logging.Logger)
        assert ctx.settings == {"base_url": "u"}
        assert repr(ctx) == "ScriptContext(plug:add-book)"

    def test_progress_reports_to_sink(self):
        seen: list = []
        ctx = ScriptContext(reader=cast(Any, _FakeFacade()),
                            ident=Identifier("plug", "add-book"),
                            progress=cast(Any, seen.append))
        ctx.progress("开始")
        ctx.progress("下载", done=1, total=3)
        assert [(p.phase, p.message or p.current, p.done, p.total)
                for p in seen] == [
            ("info", "开始", 0, 0), ("progress", "下载", 1, 3)]

    @pytest.mark.parametrize("attr", [
        "assets_dir", "root_token", "vfs", "config", "http", "lock_dir",
        "out_dir", "data_dir", "tasks_dir", "typo",
    ])
    def test_not_exposed(self, attr):
        """core 层对象、目录、拼错的属性一律 AttributeError（fail-closed）。

        ``data_dir`` 也在这里：脚本要写自己的数据只能经 ``ctx.contribute``
        （URI 鉴权），拿不到物理目录。
        """
        ctx = self._ctx()
        with pytest.raises(AttributeError, match="脚本上下文不提供"):
            getattr(ctx, attr)

    def test_settings_is_a_snapshot(self):
        ctx = self._ctx(settings={"a": 1})
        ctx.settings["a"] = 2
        ctx.settings["b"] = 3
        assert ctx.settings == {"a": 1}

    def test_cannot_set_new_attribute(self):
        ctx = self._ctx()
        with pytest.raises(AttributeError, match="脚本上下文不提供"):
            ctx.assets_dir = "x"

class TestScriptContextContribute:
    """``ctx.contribute`` = 一次 ``get://contribution/dynamic/new/...``。

    用**真** Facade + 真 token（``app_env`` 给环境、``root_token`` 给根）：
    没有「host 直写」旁路 —— 凭证没声明权限就写不进去，这是核心断言。
    """

    ITEM = {"description": "测试源", "path": "T/b/",
            "pipeline": [{"module": "sudugu:get-book",
                          "params": {"book_id": "1"}}]}
    WRITE_PERM = "get://contribution/dynamic/new/source/plug/*"

    @staticmethod
    def _ctx(token) -> ScriptContext:
        return ScriptContext(
            reader=Facade(token, registry=Session.current().get[UriRegistryComponent]()),
            ident=Identifier("plug", "add-book"))

    @staticmethod
    def _token(root, *, perms=(WRITE_PERM,), name="script/plug/add-book"):
        return Session.current().get[SecurityComponent]().derive(
            root, list(perms), kind=TokenKind.EPHEMERAL, name=name,
            ttl=60)

    @staticmethod
    def _raw(env) -> dict:
        p = env.get[PathsComponent]().data_dir / "plugins" / "plug" / "contributions.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}

    def test_writes_via_uri(self, app_env, root_token):
        env = app_env()
        view = self._ctx(self._token(root_token)).contribute(
            KIND_SOURCE, "book-1", self.ITEM)
        assert (view["id"], view["kind"], view["source"]) == (
            "plug:book-1", KIND_SOURCE, "dynamic:plug")
        assert view["replaced"] is False
        stored = self._raw(env)["sources"][0]
        assert stored["id"] == "plug:book-1"        # 落盘写限定名
        assert stored["description"] == "测试源"

    def test_accepts_identifier_object(self, app_env, root_token):
        env = app_env()
        self._ctx(self._token(root_token)).contribute(
            KIND_SOURCE, Identifier("plug", "b"), self.ITEM)
        assert [x["id"] for x in self._raw(env)["sources"]] == ["plug:b"]

    def test_second_write_replaces(self, app_env, root_token):
        env = app_env()
        ctx = self._ctx(self._token(root_token))
        ctx.contribute(KIND_SOURCE, "book-1", self.ITEM)
        view = ctx.contribute(KIND_SOURCE, "plug:book-1", self.ITEM)
        assert view["replaced"] is True
        assert len(self._raw(env)["sources"]) == 1    # 同标识 → 替换

    def test_description_fills_missing(self, app_env, root_token):
        """``description`` 只在条目自己没有描述时补上（写进文件，下次仍可见）。"""
        env = app_env()
        item = {k: v for k, v in self.ITEM.items() if k != "description"}
        self._ctx(self._token(root_token)).contribute(
            KIND_SOURCE, "book-1", item, description="补的描述")
        assert self._raw(env)["sources"][0]["description"] == "补的描述"

    def test_name_mismatch_rejected(self, app_env, root_token):
        env = app_env()
        with pytest.raises(ConfigError, match="不一致"):
            self._ctx(self._token(root_token)).contribute(
                KIND_SOURCE, "book-1",
                {**self.ITEM, "id": "other-book"})
        assert self._raw(env) == {}

    def test_non_dict_payload_rejected(self):
        with pytest.raises(ConfigError, match="必须是对象"):
            self._ctx(None).contribute(
                KIND_SOURCE, "b", "nope")  # type: ignore

    def test_without_permission_rejected(self, app_env, root_token):
        """**越权被拒**：凭证没声明这条权限 → 写不进去，且一个字节都不落盘。"""
        env = app_env()
        tok = self._token(root_token, perms=["get://content/**"])
        with pytest.raises(ConfigError, match="uri_permissions"):
            self._ctx(tok).contribute(KIND_SOURCE, "book-1", self.ITEM)
        assert self._raw(env) == {}

    def test_other_namespace_needs_its_own_grant(self, app_env, root_token):
        """权限模式钉住命名空间：给了别的插件的写权限也写不进本 ns。"""
        env = app_env()
        tok = self._token(
            root_token,
            perms=["get://contribution/dynamic/new/source/other/*"])
        with pytest.raises(ConfigError):
            self._ctx(tok).contribute(KIND_SOURCE, "book-1", self.ITEM)
        assert self._raw(env) == {}

    def test_foreign_ns_write_grant_is_dropped(self, app_env, root_token):
        """跨 ns 的写声明在**签发期**丢弃：模式写着别的 ns 也写不进去。"""
        env = app_env()
        tok = derive_script_token(
            root_token, "plug",
            _script(uri_permissions=(
                "get://contribution/dynamic/new/source/other/*",)))
        assert tok is not None
        with pytest.raises(ConfigError, match="uri_permissions"):
            self._ctx(tok).contribute(KIND_SOURCE, "other:book-1", self.ITEM)
        assert self._raw(env) == {}

    def test_ref_kind_rejected(self, app_env, root_token):
        """引用型类别（模块 / 脚本）绝不能经数据文件注入 —— 白名单挡第二道。"""
        env = app_env()
        tok = self._token(root_token,
                          perms=["get://contribution/dynamic/new/**"])
        with pytest.raises(ConfigError, match="不允许经动态层写入"):
            self._ctx(tok).contribute("module", "m", {})
        assert self._raw(env) == {}

    def test_name_is_persisted(self, app_env, root_token):
        """``name``（人读名）原样落盘，且与 id 分开：标识由 URI 段定。"""
        env = app_env()
        view = self._ctx(self._token(root_token)).contribute(
            KIND_SOURCE, "book-1", {**self.ITEM, "name": "测试书"})
        assert view["name"] == "测试书"
        stored = self._raw(env)["sources"][0]
        assert stored["name"] == "测试书"
        assert stored["id"] == "plug:book-1"     # 载荷没写 id → 由 URI 身份补齐

    def test_name_from_query_when_missing(self, app_env, root_token):
        """条目没写 ``name`` 时用 query 补；写了就**不覆盖**（不夺条目所好）。"""
        env = app_env()
        ctx = self._ctx(self._token(root_token))
        ctx.contribute(KIND_SOURCE, "book-1", dict(self.ITEM), name="查询里的名")
        assert self._raw(env)["sources"][0]["name"] == "查询里的名"
        ctx.contribute(KIND_SOURCE, "book-2",
                       {**self.ITEM, "name": "条目里的名"}, name="查询里的名")
        assert self._raw(env)["sources"][1]["name"] == "条目里的名"


# --------------------------------------------------------------------------- #
# 最小权限 token
# --------------------------------------------------------------------------- #

class TestDeriveScriptToken:
    def test_least_privilege(self, sec, root):
        tok = derive_script_token(root, "plug",
                                  _script(uri_permissions=("get://assets/**",)))
        assert tok is not None
        info = sec.lookup(tok)
        assert info.kind is TokenKind.EPHEMERAL
        assert info.name.startswith("script/plug/add-book/")
        assert "plug:add-book" in info.note
        # 声明内的放行、声明外的一律拒绝
        assert sec.check(tok, "get://assets/cache/a.png") is None
        assert sec.check(tok, "get://content/x") is not None

    def test_empty_declaration_grants_nothing(self, sec, root):
        tok = derive_script_token(root, "plug", _script())
        assert tok is not None
        assert sec.lookup(tok).permissions == ()
        assert sec.check(tok, "get://assets/cache/a.png") is not None

    def test_no_root_is_none(self):
        assert derive_script_token(None, "plug", _script()) is None

    def test_expired_parent_is_none(self, sec, root):
        short = sec.derive(root, ["get://assets/**"], name="p", ttl=0.01)
        time.sleep(0.05)
        assert derive_script_token(short, "plug", _script()) is None

    def test_narrower_parent_narrows_grants(self, sec, root):
        """父覆盖不到的声明**收窄**（派生不得放大），不是照单全收。"""
        parent = sec.derive(root, ["get://content/**"], name="p", ttl=60)
        tok = derive_script_token(parent, "plug",
                                  _script(uri_permissions=("get://assets/**",)))
        assert tok is not None
        assert sec.lookup(tok).permissions == ()
        assert sec.check(tok, "get://assets/x") is not None

    def test_ttl_clamped_to_parent(self, sec, root):
        parent = sec.derive(root, ["get://assets/**"], name="p", ttl=5)
        tok = derive_script_token(parent, "plug",
                                  _script(uri_permissions=("get://assets/**",)),
                                  ttl=3600)
        assert tok is not None
        assert sec.lookup(tok).expires_at - time.time() <= 5

    def test_bad_ttl_rejected(self, sec, root):
        with pytest.raises(ValueError, match="TTL"):
            derive_script_token(root, "plug", _script(), ttl=0)

    def test_repeat_derivation_has_distinct_names(self, sec, root):
        """脚本可重复运行：名字带随机段，不会撞名。"""
        first = derive_script_token(root, "plug", _script())
        second = derive_script_token(root, "plug", _script())
        a = sec.lookup(first)
        b = sec.lookup(second)
        assert a is not None and b is not None
        assert a.name != b.name
        assert a.name.startswith("script/plug/add-book/")

    def test_unpinned_contribution_write_is_dropped(self, sec, root):
        """证明不了 ns 固定的写权限在签发期丢弃（运行期不可越权）。"""
        tok = derive_script_token(
            root, "plug",
            _script(uri_permissions=("get://contribution/**",)))
        assert tok is not None
        info = sec.lookup(tok)
        assert info is not None
        assert info.permissions == ()
        assert sec.check(
            tok, "get://contribution/dynamic/new/source/other/x") is not None

    def test_pinned_contribution_write_is_kept(self, sec, root):
        tok = derive_script_token(
            root, "plug",
            _script(uri_permissions=(
                "get://contribution/dynamic/new/source/{ns}/*",)))
        assert tok is not None
        info = sec.lookup(tok)
        assert info is not None
        assert info.permissions == (
            "get://contribution/dynamic/new/source/plug/*",)
        assert sec.check(
            tok, "get://contribution/dynamic/new/source/plug/b") is None
        assert sec.check(
            tok, "get://contribution/dynamic/new/source/other/b") is not None

    def test_parent_name_does_not_change_pinning(self, sec, root):
        """ns 收敛看模式，不看父名（生产父名是 ``component/cli/...``）。"""
        parent = sec.derive(root, ["*://**"],
                            name="component/cli/scripts/run")
        tok = derive_script_token(
            parent, "plug",
            _script(uri_permissions=(
                "get://contribution/dynamic/new/source/{ns}/*",)))
        assert tok is not None
        info = sec.lookup(tok)
        assert info is not None
        assert info.name.startswith("component/cli/scripts/run/script/plug/")
        assert sec.check(
            tok, "get://contribution/dynamic/new/source/other/b") is not None


# --------------------------------------------------------------------------- #
# 命令层：argv 透传
# --------------------------------------------------------------------------- #

class TestScriptArgv:
    """``_script_argv`` 的透传重建（argparse 的 ``--`` 行为不一致，故以尾段为准）。"""

    @staticmethod
    def _args(argv, tail) -> argparse.Namespace:
        return argparse.Namespace(argv=argv, reserved_tail=tail)

    def test_no_separator(self):
        assert _script_argv(self._args(["--url", "X"], None)) == ["--url", "X"]

    def test_separator_eaten_by_argparse(self):
        """``run t -- --url X``：argparse 把分隔符吃掉了，argv 就是答案。"""
        assert _script_argv(self._args(["--url", "X"], ["--url", "X"])) == [
            "--url", "X"]

    def test_separator_left_in_remainder(self):
        """``run t --force -- --url X``：分隔符留在 REMAINDER 里，按尾段重建。"""
        assert _script_argv(self._args(["--force", "--", "--url", "X"],
                                       ["--url", "X"])) == [
            "--force", "--url", "X"]

    def test_empty_tail(self):
        assert _script_argv(self._args(["--"], [])) == []
        assert _script_argv(self._args([], [])) == []
        assert _script_argv(self._args(["--force", "--"], [])) == ["--force"]

    def test_only_tail(self):
        assert _script_argv(self._args(["--", "a"], ["a"])) == ["a"]

    def test_fallback_appends(self):
        assert _script_argv(self._args(["a"], ["b"])) == ["a", "b"]


class TestScriptsParser:
    """真实 parser：``run`` 之后（含 ``--`` 之后）的 token 必须是脚本的。"""

    @staticmethod
    def _parse(argv):
        return build_parser().parse_args(argv)

    @staticmethod
    def _parse_like_main(raw: list):
        """按 ``Cli`` 的口径解析：先 extract_reserved，再注入尾段。"""
        reserved = extract_reserved(raw)
        args = build_parser().parse_args(reserved.argv)
        args.reserved_tail = reserved.tail
        return args

    def test_run_captures_option_like_tokens(self):
        args = self._parse(["scripts", "run", "plug:echo", "--force",
                            "--url", "X"])
        assert args.argv == ["--force", "--url", "X"]

    def test_run_captures_reserved_like_tokens(self):
        args = self._parse(["scripts", "run", "plug:echo", "-clog.level=W"])
        assert args.argv == ["-clog.level=W"]

    def test_terminator_is_stripped_from_script_argv(self):
        """``--`` 之后的内容逐字交给脚本，分隔符本身不进 argv。"""
        reserved = extract_reserved(["scripts", "run", "plug:echo", "--",
                                     "-cx=y"])
        assert reserved.tail == ["-cx=y"]
        assert _script_argv(self._parse_like_main(
            ["scripts", "run", "plug:echo", "--", "-cx=y"])) == ["-cx=y"]

    def test_terminator_keeps_leading_tokens(self):
        args = self._parse_like_main(["scripts", "run", "plug:echo", "--force",
                                      "--", "-cx=y"])
        assert _script_argv(args) == ["--force", "-cx=y"]

    def test_stray_separator_is_dropped_without_tail(self):
        """兜底：调用方绕过 Cli 注入时，REMAINDER 里的分隔符不该漏给脚本。"""
        assert _script_argv(argparse.Namespace(
            argv=["--force", "--", "-cx=y"], reserved_tail=None)) == ["--force"]

    def test_info_names(self):
        assert self._parse(["scripts", "info", "a", "b"]).names == ["a", "b"]
        assert self._parse(["scripts", "info"]).names == []

    def test_list_rejects_name(self):
        with pytest.raises(SystemExit) as e:
            self._parse(["scripts", "list", "plug:echo"])
        assert int(e.value.code or 0) == 2

    def test_requires_subcommand(self):
        with pytest.raises(SystemExit) as e:
            self._parse(["scripts"])
        assert int(e.value.code or 0) == 2


# --------------------------------------------------------------------------- #
# 命令层：list / info / run（合成插件）
# --------------------------------------------------------------------------- #

