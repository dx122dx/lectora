# -*- coding: utf-8 -*-
"""插件脚本模型：声明展开 / 受限上下文 / 最小权限 token。

（``scripts list / info / run`` 命令层的测试在同一个文件里追加。）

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
from lectora.cli._main import startup_tokens
from lectora.cli._parser import build_parser
from lectora.cli._reserved import extract_reserved
from lectora.cli.commands.scripts import _script_argv, cmd_scripts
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
from tests._paths import ROOT


def _script(**kw) -> PluginScript:
    kw.setdefault("id", "add-book")
    return PluginScript(manifest=ScriptManifest(**kw),
                        run=lambda ctx, argv: 0)


class _FakeFacade:
    """身份替身：``ScriptContext`` 只把 ``reader`` 原样透出。"""


@pytest.fixture
def sec():
    """默认 SecurityManager 单例（每个用例重建：ROOT 只能取一次）。"""
    yield Session.current().security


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
            reader=Facade(token, registry=Session.current().uri_registry),
            ident=Identifier("plug", "add-book"))

    @staticmethod
    def _token(root, *, perms=(WRITE_PERM,), prefix="script/plug"):
        return Session.current().security.derive(
            root, list(perms), kind=TokenKind.EPHEMERAL, prefix=prefix,
            ttl=60)

    @staticmethod
    def _raw(env) -> dict:
        p = env.paths.data_dir / "plugins" / "plug" / "contributions.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}

    def test_writes_via_uri(self, app_env, root_token):
        env = app_env()
        view = self._ctx(self._token(root_token)).contribute(
            KIND_SOURCE, "book-1", self.ITEM)
        assert (view.get("id"), view.get("kind"), view.get("source")) == (
            "plug:book-1", KIND_SOURCE, "dynamic:plug")
        assert view.get("replaced") is False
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
        assert view.get("replaced") is True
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

    def test_script_prefix_confines_namespace(self, app_env, root_token):
        """第二道约束：token 前缀是 ``script/plug`` 时，**即使权限模式放行**别的
        命名空间也不能写（纵深防御：数据会被当配置执行）。"""
        env = app_env()
        tok = self._token(
            root_token,
            perms=["get://contribution/dynamic/new/source/other/*"],
            prefix="script/plug")
        with pytest.raises(ConfigError, match="只能写自己命名空间"):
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
        assert view.get("name") == "测试书"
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
    def test_least_privilege(self, sec):
        tok = derive_script_token(sec.take_root(), "plug",
                                  _script(uri_permissions=("get://assets/**",)))
        assert tok is not None
        info = sec.lookup(tok)
        assert info.kind is TokenKind.EPHEMERAL
        assert info.prefix == "script/plug"
        assert "plug:add-book" in info.note
        # 声明内的放行、声明外的一律拒绝
        assert sec.check(tok, "get://assets/cache/a.png") is None
        assert sec.check(tok, "get://content/x") is not None

    def test_empty_declaration_grants_nothing(self, sec):
        tok = derive_script_token(sec.take_root(), "plug", _script())
        assert tok is not None
        assert sec.lookup(tok).permissions == ()
        assert sec.check(tok, "get://assets/cache/a.png") is not None

    def test_no_root_is_none(self):
        assert derive_script_token(None, "plug", _script()) is None

    def test_expired_parent_is_none(self, sec):
        root = sec.take_root()
        short = sec.derive(root, ["get://assets/**"], prefix="p", ttl=0.01)
        time.sleep(0.05)
        assert derive_script_token(short, "plug", _script()) is None

    def test_narrower_parent_narrows_grants(self, sec):
        """父覆盖不到的声明**收窄**（派生不得放大），不是照单全收。"""
        parent = sec.derive(sec.take_root(), ["get://content/**"],
                            prefix="p", ttl=60)
        tok = derive_script_token(parent, "plug",
                                  _script(uri_permissions=("get://assets/**",)))
        assert tok is not None
        assert sec.lookup(tok).permissions == ()
        assert sec.check(tok, "get://assets/x") is not None

    def test_ttl_clamped_to_parent(self, sec):
        parent = sec.derive(sec.take_root(), ["get://assets/**"],
                            prefix="p", ttl=5)
        tok = derive_script_token(parent, "plug",
                                  _script(uri_permissions=("get://assets/**",)),
                                  ttl=3600)
        assert tok is not None
        assert sec.lookup(tok).expires_at - time.time() <= 5

    def test_bad_ttl_rejected(self, sec):
        with pytest.raises(ValueError, match="TTL"):
            derive_script_token(sec.take_root(), "plug", _script(), ttl=0)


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
        """按 ``_main.py`` 的口径解析：先 extract_reserved，再注入尾段。"""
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
        """兜底：调用方绕过 _main.py 注入时，REMAINDER 里的分隔符不该漏给脚本。"""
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

_ECHO_CODE = '''\
from lectora.components.plugin.script import PluginScript, ScriptManifest


def run(ctx, argv):
    print("ARGV=" + "|".join(argv))
    print("PLUGIN=" + str(ctx.plugin))
    return 7


SCRIPT = PluginScript(
    manifest=ScriptManifest("echo", description="回显参数",
                            uri_permissions=("get://assets/**",)),
    run=run,
)
'''

_BOOM_CODE = '''\
from lectora.components.plugin.script import PluginScript, ScriptManifest


def run(ctx, argv):
    raise RuntimeError("炸了")


SCRIPT = PluginScript(manifest=ScriptManifest("boom"), run=run)
'''

_CONTRIB_CODE = '''\
from lectora.components.plugin.script import PluginScript, ScriptManifest


def run(ctx, argv):
    ctx.contribute("source", "book-1", {
        "description": "脚本加的书",
        "path": "T/book-1/",
        "pipeline": [{"module": "plug:noop", "params": {}}],
    })
    return 0


SCRIPT = PluginScript(manifest=ScriptManifest("add-book"), run=run)
'''


def _project(tmp_path: Path, scripts: dict, *,
             trusted: bool = True, perms: dict | None = None) -> AppConfig:
    """造一个带脚本声明的插件项目（插件目录 + 数据 / 内容 / 资源目录）。

    ``perms``：脚本名 → ``uri_permissions``（不给 = 不声明 —— 用于测「没声明权限
    就写不进去」）。
    """
    for d in ("data", "content", "assets", "tasks"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    plug = tmp_path / "plugins" / "plug"
    (plug / "scripts").mkdir(parents=True, exist_ok=True)
    for name, code in scripts.items():
        (plug / "scripts" / f"{name}.py").write_text(code, encoding="utf-8")
    decls: dict = {}
    for name in scripts:
        ref = f"scripts.{name}:SCRIPT"
        declared = (perms or {}).get(name)
        decls[name] = (ref if not declared
                       else {"ref": ref, "uri_permissions": declared})
    (plug / "plugin.json").write_text(json.dumps({
        "id": "plug", "version": "2.0.0", "api_version": 2,
        "provides": {"scripts": decls},
    }, ensure_ascii=False), encoding="utf-8")
    overrides = {"plugin.trusted": "true"} if trusted else {}
    return make_config(root=tmp_path, overrides=overrides)


def _load(config: AppConfig) -> AppConfig:
    """返回配置对象；插件注册表由 Session 按需加载（测试不预先装配）。"""
    return config


@contextlib.contextmanager
def _open(config: AppConfig, **fields):
    """新 Session + 作用域：命令跑在独立环境里，断言可在作用域内继续。"""
    sess = make_session_from(config, args=argparse.Namespace(**fields))
    with session_scope(sess, global_fallback=True):
        cli_token, _app = startup_tokens(sess)
        yield sess, cli_token


def _run_code(config: AppConfig, action: str, **fields) -> int:
    """跑一次 scripts 子命令并取退出码（``reserved_tail`` 由 _main.py 注入）。"""
    fields["scripts_cmd"] = action
    with _open(config, **fields) as (sess, token):
        with pytest.raises(SystemExit) as e:
            cmd_scripts(sess, token)
        return int(e.value.code or 0)


class TestCmdScriptsListInfo:
    def test_list(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "list") == 0
        out = capsys.readouterr().out
        assert "plug:echo" in out
        assert "回显参数" in out

    def test_list_without_scripts(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {}))
        assert _run_code(env, "list") == 0
        assert "没有插件提供脚本" in capsys.readouterr().out

    def test_list_shows_untrusted_reason(self, tmp_path, capsys):
        """未信任 → 列不出脚本，但要说明原因与下一步。"""
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE},
                                trusted=False))
        assert _run_code(env, "list") == 0
        captured = capsys.readouterr()
        assert "untrusted" in captured.err
        assert "plugins trust plug" in captured.err

    def test_list_when_plugins_disabled(self, tmp_path, capsys):
        config = make_config(root=tmp_path,
                           overrides={"plugin.enabled": "false"})
        assert _run_code(config, "list") == 0
        assert "插件未启用" in capsys.readouterr().err

    def test_info_all(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "info", names=[]) == 0
        out = capsys.readouterr().out
        assert "plug:echo" in out
        assert "get://assets/**" in out       # 所需权限
        assert "plugin:plug" in out           # 来源

    def test_info_by_name(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "info", names=["plug:echo"]) == 0
        assert "plug:echo" in capsys.readouterr().out

    def test_info_bare_name(self, tmp_path, capsys):
        """裸名走「内置优先 + 插件唯一匹配」。"""
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "info", names=["echo"]) == 0
        assert "plug:echo" in capsys.readouterr().out

    def test_info_missing_exits_1(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "info", names=["nosuch"]) == 4
        assert "未找到脚本" in capsys.readouterr().err


class TestCmdScriptsRun:
    def test_passthrough_and_exit_code(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        code = _run_code(env, "run", name="plug:echo",
                         argv=["--force", "--url", "X"], reserved_tail=None)
        assert code == 7                       # 退出码 = 脚本返回值
        out = capsys.readouterr().out
        assert "ARGV=--force|--url|X" in out
        assert "PLUGIN=plug" in out            # 上下文拿到了插件身份

    def test_run_creates_task(self, tmp_path):
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        with _open(config, scripts_cmd="run", name="plug:echo", argv=[],
                   reserved_tail=None) as (sess, token):
            with pytest.raises(SystemExit):
                cmd_scripts(sess, token)
            task = sess.tasks.get("script", "plug:echo")
            assert task is not None
            assert task.snapshot.get("state") == "done"

    def test_reserved_params_pass_through_after_terminator(self, tmp_path,
                                                          capsys):
        """``--`` 之后连 ``-c`` 形态都原样给脚本（不被保留参数解析吃掉）。"""
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        reserved = extract_reserved(["run", "plug:echo", "--", "-cx=y"])
        args = argparse.Namespace(scripts_cmd="run", name="plug:echo")
        args.argv = ["--", "-cx=y"]
        args.reserved_tail = reserved.tail
        sess = make_session_from(config, args=args)
        with session_scope(sess, global_fallback=True):
            cli_token, _app = startup_tokens(sess)
            with pytest.raises(SystemExit) as e:
                cmd_scripts(sess, cli_token)
            assert int(e.value.code or 0) == 7
        assert "ARGV=-cx=y" in capsys.readouterr().out

    def test_no_args(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "run", name="plug:echo", argv=[],
                         reserved_tail=None) == 7
        assert "ARGV=" in capsys.readouterr().out

    def test_missing_script_exits_1(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(env, "run", name="nosuch", argv=[],
                         reserved_tail=None) == 4
        assert "未找到脚本" in capsys.readouterr().err

    def test_script_crash_is_reported(self, tmp_path, capsys):
        env = _load(_project(tmp_path, {"boom": _BOOM_CODE}))
        assert _run_code(env, "run", name="plug:boom", argv=[],
                         reserved_tail=None) == 8
        assert "脚本执行失败" in capsys.readouterr().err

    def test_plugins_disabled_exits_1(self, tmp_path, capsys):
        config = make_config(root=tmp_path,
                           overrides={"plugin.enabled": "false"})
        assert _run_code(config, "run", name="plug:echo", argv=[],
                         reserved_tail=None) == 5
        assert "插件未启用" in capsys.readouterr().err

    def test_contribute_writes_overlay(self, tmp_path, capsys):
        """跑通整条链：脚本经 ctx.contribute → 贡献 URI → 下次加载看得到。

        前提是**声明了权限**（没声明就写不进去，见下一个用例）。
        """
        env = _load(_project(
            tmp_path, {"add-book": _CONTRIB_CODE},
            perms={"add-book": [
                "get://contribution/dynamic/new/source/plug/*"]}))
        assert _run_code(env, "run", name="plug:add-book", argv=[],
                         reserved_tail=None) == 0

        raw = json.loads(
            (tmp_path / "data" / "plugins" / "plug"
             / "contributions.json").read_text(encoding="utf-8"))
        assert raw["sources"][0]["id"] == "plug:book-1"

        trusted = _load(make_config(root=tmp_path,
                                  overrides={"plugin.trusted": "true"}))
        with _open(trusted, scripts_cmd="list") as (sess, token):
            reg = sess.plugin_registry
            assert reg is not None
            names = [c.qualified_name for c in reg.sources]
            assert names == ["plug:book-1"]
            assert reg.sources[0].description == "脚本加的书"

    def test_contribute_needs_declared_permission(self, tmp_path, capsys):
        """没声明权限 → 脚本写不进去：CLI 退出码 1，且**不落盘**。"""
        env = _load(_project(tmp_path, {"add-book": _CONTRIB_CODE}))
        assert _run_code(env, "run", name="plug:add-book", argv=[],
                         reserved_tail=None) == 8
        assert not (tmp_path / "data" / "plugins" / "plug"
                    / "contributions.json").exists()
        assert "脚本执行失败" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# -cplugin:<ns>:<key>=<v>（真命令行端到端）
# --------------------------------------------------------------------------- #

_REPO = ROOT

_DUMP_CODE = '''\
from lectora.components.plugin.script import PluginScript, ScriptManifest


def run(ctx, argv):
    for k in sorted(ctx.settings):
        print(f"{k}={ctx.settings[k]}")
    return 0


SCRIPT = PluginScript(manifest=ScriptManifest("dump"), run=run)
'''


@pytest.mark.e2e
class TestCliOverrideEndToEnd:
    """``-cplugin:<ns>:<key>=<v>`` 一路到达脚本的 ``ctx.settings``。

    走子进程：解析与装配都在 ``cli/_main.py``，``cmd_scripts`` 只是消费者。
    顺带钉住优先级（**CLI 覆盖 > 配置文件**）与「不落盘」。
    """

    @staticmethod
    def _run_cli(root: Path, *args: str):
        return subprocess.run(
            [sys.executable, str(_REPO / "main.py"), f"-Droot={root}", *args],
            capture_output=True, text=True, encoding="utf-8", timeout=180,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def test_override_beats_file_and_is_not_persisted(self, tmp_path):
        _project(tmp_path, {"dump": _DUMP_CODE})
        PluginSettingsStore(tmp_path / "data").save("plug", {"base_url": "file://"})

        r = self._run_cli(tmp_path, "-cplugin.trusted=true",
                          "-cplugin:plug:base_url=https://cli/",
                          "scripts", "run", "plug:dump")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "base_url=https://cli/" in r.stdout
        # 不落盘：文件里仍是原值
        assert PluginSettingsStore(tmp_path / "data").load("plug", with_overrides=False) == {"base_url": "file://"}

    def test_file_value_without_override(self, tmp_path):
        _project(tmp_path, {"dump": _DUMP_CODE})
        PluginSettingsStore(tmp_path / "data").save("plug", {"base_url": "file://"})
        r = self._run_cli(tmp_path, "-cplugin.trusted=true",
                          "scripts", "run", "plug:dump")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "base_url=file://" in r.stdout
