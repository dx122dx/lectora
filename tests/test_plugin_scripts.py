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

import json
import time
from pathlib import Path

import pytest

from src.core.config import ConfigError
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
