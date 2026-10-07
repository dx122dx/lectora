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
import json
import time
from pathlib import Path

import pytest

from src.cli._parser import build_parser
from src.cli._reserved import extract_reserved
from src.cli.commands.scripts import _script_argv, cmd_scripts
from src.core.config import AppConfig, ConfigError
from src.plugin.loader import load_plugins
from src.core.identifier import Identifier
from src.module.module import ModuleManifest
from src.module.permissions import resolve_placeholders
from src.plugin.contribution import KIND_SOURCE, KIND_SCRIPT
from src.plugin.kinds import KIND_SPECS, parse_provides
from src.plugin.script import (PluginScript, ScriptContext, ScriptManifest,
                               derive_script_token)
from src.security import (TokenKind, get_default_security,
                          reset_default_security)


def _script(**kw) -> PluginScript:
    kw.setdefault("name", "add-book")
    return PluginScript(manifest=ScriptManifest(**kw),
                        run=lambda ctx, argv: 0)


class _FakeFacade:
    """只记录调用的 UriFacade 替身（``send`` 的委托口径）。"""

    def __init__(self) -> None:
        self.calls: list = []

    def send(self, operation: str, path: str, /, **kwargs):
        self.calls.append((operation, path, kwargs))
        return "resp"


@pytest.fixture
def sec():
    """默认 SecurityManager 单例（每个用例重建：ROOT 只能取一次）。"""
    reset_default_security()
    yield get_default_security()
    reset_default_security()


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
        """抽实现不改语义：模块侧行为与改造前逐条一致。"""
        m = ModuleManifest(name="mod", io={}, uri_permissions=(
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
        m = ScriptManifest(name="add-book",
                           uri_permissions=("get://assets/sources/{ns}:{name}/**",
                                            "get://content/**"))
        assert m.resolve_uri_permissions("plug", "add-book") == (
            "get://assets/sources/plug:add-book/**", "get://content/**")

    def test_defaults(self):
        m = ScriptManifest(name="s")
        assert (m.description, m.usage, m.uri_permissions) == ("", "", ())


# --------------------------------------------------------------------------- #
# 声明展开（类别表）
# --------------------------------------------------------------------------- #

_SCRIPT_CODE = (
    "from src.plugin.script import PluginScript, ScriptManifest\n"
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
    from src.plugin.root import PluginRoot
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
    def _ctx(tmp_path, *, facade=None, settings=None) -> ScriptContext:
        return ScriptContext(uri=facade, ident=Identifier("plug", "add-book"),
                             assets_dir=tmp_path, settings=settings)

    def test_exposed_capabilities(self, tmp_path):
        facade = _FakeFacade()
        ctx = self._ctx(tmp_path, facade=facade, settings={"base_url": "u"})
        assert ctx.uri is facade
        assert ctx.plugin == "plug"
        assert ctx.name == "add-book"
        assert ctx.ident == Identifier("plug", "add-book")
        assert callable(ctx.log)
        assert ctx.settings == {"base_url": "u"}
        assert repr(ctx) == "ScriptContext(plug:add-book)"

    @pytest.mark.parametrize("attr", [
        "assets_dir", "root_token", "vfs", "config", "http", "lock_dir",
        "out_dir", "data_dir", "export_dir", "typo",
    ])
    def test_not_exposed(self, tmp_path, attr):
        """core 层对象与拼错的属性一律 AttributeError（fail-closed）。"""
        ctx = self._ctx(tmp_path)
        with pytest.raises(AttributeError, match="脚本上下文不提供"):
            getattr(ctx, attr)

    def test_settings_is_a_snapshot(self, tmp_path):
        ctx = self._ctx(tmp_path, settings={"a": 1})
        ctx.settings["a"] = 2
        ctx.settings["b"] = 3
        assert ctx.settings == {"a": 1}

    def test_cannot_set_new_attribute(self, tmp_path):
        ctx = self._ctx(tmp_path)
        with pytest.raises(AttributeError, match="脚本上下文不提供"):
            ctx.assets_dir = tmp_path

    def test_send_delegates_to_facade(self, tmp_path):
        facade = _FakeFacade()
        ctx = self._ctx(tmp_path, facade=facade)
        assert ctx.send("get", "assets/x.json") == "resp"
        assert ctx.send("open", "assets/y", mode="wb") == "resp"
        assert facade.calls == [("get", "assets/x.json", {}),
                                ("open", "assets/y", {"mode": "wb"})]


class TestScriptContextContribute:
    @staticmethod
    def _ctx(tmp_path, ns="plug") -> ScriptContext:
        return ScriptContext(uri=None, ident=Identifier(ns, "add-book"),
                             assets_dir=tmp_path)

    ITEM = {"description": "测试源", "path": "T/b/",
            "pipeline": [{"module": "shudugu.org:get-book",
                          "params": {"book_id": "1"}}]}

    def test_writes_qualified_name(self, tmp_path):
        ctx = self._ctx(tmp_path)
        path = ctx.contribute(KIND_SOURCE, "book-1", self.ITEM)
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["sources"][0]["name"] == "plug:book-1"

    def test_accepts_identifier_object(self, tmp_path):
        ctx = self._ctx(tmp_path)
        path = ctx.contribute(KIND_SOURCE, Identifier("plug", "b"), self.ITEM)
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert [x["name"] for x in raw["sources"]] == ["plug:b"]

    def test_name_mismatch_rejected(self, tmp_path):
        ctx = self._ctx(tmp_path)
        with pytest.raises(ConfigError, match="不一致"):
            ctx.contribute(KIND_SOURCE, "book-1",
                           {**self.ITEM, "name": "other-book"})

    def test_same_name_is_fine(self, tmp_path):
        ctx = self._ctx(tmp_path)
        ctx.contribute(KIND_SOURCE, "book-1",
                       {**self.ITEM, "name": "book-1"})
        ctx.contribute(KIND_SOURCE, "plug:book-1", self.ITEM)
        raw = json.loads(
            (tmp_path / "local" / "plugins" / "plug"
             / "contributions.json").read_text(encoding="utf-8"))
        assert len(raw["sources"]) == 1              # 同标识 → 替换

    def test_non_dict_payload_rejected(self, tmp_path):
        ctx = self._ctx(tmp_path)
        with pytest.raises(ConfigError, match="必须是对象"):
            ctx.contribute(KIND_SOURCE, "b", "nope")

    def test_cross_namespace_rejected(self, tmp_path):
        ctx = self._ctx(tmp_path)
        with pytest.raises(ConfigError, match="只能写本插件命名空间"):
            ctx.contribute(KIND_SOURCE, "other:b", self.ITEM)

    def test_ref_kind_rejected(self, tmp_path):
        """脚本只能追加数据型贡献（引用型类别给 reference 也没用）。"""
        ctx = self._ctx(tmp_path)
        with pytest.raises(ConfigError):
            ctx.contribute("module", "m", {})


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
from src.plugin.script import PluginScript, ScriptManifest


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
from src.plugin.script import PluginScript, ScriptManifest


def run(ctx, argv):
    raise RuntimeError("炸了")


SCRIPT = PluginScript(manifest=ScriptManifest("boom"), run=run)
'''

_CONTRIB_CODE = '''\
from src.plugin.script import PluginScript, ScriptManifest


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
             trusted: bool = True) -> AppConfig:
    """造一个带脚本声明的插件项目（插件目录 + 数据 / 内容 / 资源目录）。"""
    for d in ("data", "content", "assets", "exports"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    plug = tmp_path / "plugins" / "plug"
    (plug / "scripts").mkdir(parents=True, exist_ok=True)
    for name, code in scripts.items():
        (plug / "scripts" / f"{name}.py").write_text(code, encoding="utf-8")
    (plug / "plugin.json").write_text(json.dumps({
        "name": "plug", "version": "2.0.0", "api_version": 2,
        "provides": {"scripts": {
            name: f"scripts.{name}:SCRIPT" for name in scripts}},
    }, ensure_ascii=False), encoding="utf-8")
    overrides = {"plugin.trusted": "true"} if trusted else {}
    return AppConfig(root=tmp_path, overrides=overrides)


def _load(config: AppConfig) -> AppConfig:
    config.plugin_registry = load_plugins(config)
    return config


def _run_code(config: AppConfig, action: str, **fields) -> int:
    """跑一次 scripts 子命令并取退出码（``reserved_tail`` 由 _main.py 注入）。"""
    args = argparse.Namespace(scripts_cmd=action, **fields)
    with pytest.raises(SystemExit) as e:
        cmd_scripts(args, config)
    return int(e.value.code or 0)


class TestCmdScriptsListInfo:
    def test_list(self, tmp_path, capsys):
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(config, "list") == 0
        out = capsys.readouterr().out
        assert "plug:echo" in out
        assert "回显参数" in out

    def test_list_without_scripts(self, tmp_path, capsys):
        config = _load(_project(tmp_path, {}))
        assert _run_code(config, "list") == 0
        assert "没有插件提供脚本" in capsys.readouterr().out

    def test_list_shows_untrusted_reason(self, tmp_path, capsys):
        """未信任 → 列不出脚本，但要说明原因与下一步。"""
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE},
                                trusted=False))
        assert _run_code(config, "list") == 0
        captured = capsys.readouterr()
        assert "untrusted" in captured.err
        assert "plugins trust plug" in captured.err

    def test_list_when_plugins_disabled(self, tmp_path, capsys):
        config = AppConfig(root=tmp_path,
                           overrides={"plugin.enabled": "false"})
        config.plugin_registry = None
        assert _run_code(config, "list") == 0
        assert "插件未启用" in capsys.readouterr().err

    def test_info_all(self, tmp_path, capsys):
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(config, "info", names=[]) == 0
        out = capsys.readouterr().out
        assert "plug:echo" in out
        assert "get://assets/**" in out       # 所需权限
        assert "plugin:plug" in out           # 来源

    def test_info_by_name(self, tmp_path, capsys):
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(config, "info", names=["plug:echo"]) == 0
        assert "plug:echo" in capsys.readouterr().out

    def test_info_bare_name(self, tmp_path, capsys):
        """裸名走「内置优先 + 插件唯一匹配」。"""
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(config, "info", names=["echo"]) == 0
        assert "plug:echo" in capsys.readouterr().out

    def test_info_missing_exits_1(self, tmp_path, capsys):
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(config, "info", names=["nosuch"]) == 1
        assert "未找到脚本" in capsys.readouterr().err


class TestCmdScriptsRun:
    def test_passthrough_and_exit_code(self, tmp_path, capsys):
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        code = _run_code(config, "run", name="plug:echo",
                         argv=["--force", "--url", "X"], reserved_tail=None)
        assert code == 7                       # 退出码 = 脚本返回值
        out = capsys.readouterr().out
        assert "ARGV=--force|--url|X" in out
        assert "PLUGIN=plug" in out            # 上下文拿到了插件身份

    def test_reserved_params_pass_through_after_terminator(self, tmp_path,
                                                          capsys):
        """``--`` 之后连 ``-c`` 形态都原样给脚本（不被保留参数解析吃掉）。"""
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        reserved = extract_reserved(["run", "plug:echo", "--", "-cx=y"])
        args = argparse.Namespace(scripts_cmd="run", name="plug:echo")
        args.argv = ["--", "-cx=y"]
        args.reserved_tail = reserved.tail
        with pytest.raises(SystemExit) as e:
            cmd_scripts(args, config)
        assert int(e.value.code or 0) == 7
        assert "ARGV=-cx=y" in capsys.readouterr().out

    def test_no_args(self, tmp_path, capsys):
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(config, "run", name="plug:echo", argv=[],
                         reserved_tail=None) == 7
        assert "ARGV=" in capsys.readouterr().out

    def test_missing_script_exits_1(self, tmp_path, capsys):
        config = _load(_project(tmp_path, {"echo": _ECHO_CODE}))
        assert _run_code(config, "run", name="nosuch", argv=[],
                         reserved_tail=None) == 1
        assert "未找到脚本" in capsys.readouterr().err

    def test_script_crash_is_reported(self, tmp_path, capsys):
        config = _load(_project(tmp_path, {"boom": _BOOM_CODE}))
        assert _run_code(config, "run", name="plug:boom", argv=[],
                         reserved_tail=None) == 1
        assert "脚本执行失败" in capsys.readouterr().err

    def test_plugins_disabled_exits_1(self, tmp_path, capsys):
        config = AppConfig(root=tmp_path,
                           overrides={"plugin.enabled": "false"})
        config.plugin_registry = None
        assert _run_code(config, "run", name="plug:echo", argv=[],
                         reserved_tail=None) == 1
        assert "插件未启用" in capsys.readouterr().err

    def test_contribute_writes_overlay(self, tmp_path, capsys):
        """跑通整条链：脚本经 ctx.contribute 追加贡献 → 下次加载看得到。"""
        config = _load(_project(tmp_path, {"add-book": _CONTRIB_CODE}))
        assert _run_code(config, "run", name="plug:add-book", argv=[],
                         reserved_tail=None) == 0

        again = _load(AppConfig(root=tmp_path,
                                overrides={"plugin.trusted": "true"}))
        names = [c.qualified_name for c in again.plugin_registry.sources]
        assert names == ["plug:book-1"]
        assert again.plugin_registry.sources[0].description == "脚本加的书"
