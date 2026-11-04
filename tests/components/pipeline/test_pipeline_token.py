# -*- coding: utf-8 -*-
"""占位符 pipeline 的凭证：派生最小权限 persistent token、存进概念文件、
延迟执行时装回 ModuleContext。

覆盖 lectora/pipeline/steps.py 的 PipelineFile / write_pipeline_file /
load_pipeline_file / derive_pipeline_token / required_uri_permissions，以及
builtin:create-placeholder 在写盘时派生 token 的行为。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

from lectora.components.module.builtins.transform import CREATE_PLACEHOLDER
from lectora.components.content.vfs import VFS
from lectora.components.module import bundle as B
from lectora.utils.console import NullSink
from lectora.utils.http import default_http
from tests.support import make_registry
from lectora.components.module.policy import ParallelPolicy
from lectora.components.module.policy import RetryPolicy
from lectora.components.content.model import Chapter
from lectora.components.module.bundle import Bundle, BundleGroup
from lectora.components.module.context import ModuleContext
from lectora.components.module.module import Module, ModuleManifest
from lectora.components.pipeline.steps import (derive_pipeline_token, load_pipeline_def,
                                load_pipeline_file, required_uri_permissions,
                                run_subpipeline, write_pipeline_file)
from lectora.components.security import TokenKind, TokenLike, TokenStr
from lectora.core.session import Session

_SUB = ["get-web",
        {"module": "process-html", "params": {"split_on": "h2"}},
        "update-library"]


def _parent_token(permissions: list[str]) -> TokenLike:
    """经 ROOT 派生一个受限的 runtime token（模拟源更新 / 插件的身份）。

    每个测试只调用一次（``take_root()`` 一次性入口）。
    """
    sec = Session.current().security
    return sec.derive(sec.take_root(), permissions, kind=TokenKind.RUNTIME,
                      prefix="sources/parent")


def _write_ph(data_dir: Path, name: str, payload) -> Path:
    (data_dir / "lock").mkdir(parents=True, exist_ok=True)
    p = data_dir / "lock" / name
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def _chapter(name: str) -> Chapter:
    return Chapter.from_raw("A/1", f"---\ntitle: T\npipeline: {name}\n---\n\n正文")


# --------------------------------------------------------------------------- #
# 概念文件形态
# --------------------------------------------------------------------------- #

def test_write_without_token_stays_list(tmp_path: Path):
    p = tmp_path / "p.json"
    write_pipeline_file(p, _SUB)

    assert json.loads(p.read_text(encoding="utf-8")) == _SUB


def test_write_with_token_is_object(tmp_path: Path):
    p = tmp_path / "p.json"
    tok = TokenStr("persistent:pipelines/x/abcdef")
    write_pipeline_file(p, _SUB, tok)

    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["token"] == "persistent:pipelines/x/abcdef"
    assert raw["steps"] == _SUB


def test_load_list_form(tmp_path: Path):
    _write_ph(tmp_path, "pipeline-c.json", _SUB)
    ch = _chapter("lock/pipeline-c.json")

    pf = load_pipeline_file(ch, tmp_path)
    assert pf.token is None
    assert pf.steps == [
        {"module": "get-web", "params": {}},
        {"module": "process-html", "params": {"split_on": "h2"}},
        {"module": "update-library", "params": {}},
    ]
    assert load_pipeline_def(ch, tmp_path) == pf.steps


def test_load_object_form_keeps_token(tmp_path: Path):
    name = "pipeline-d.json"
    _write_ph(tmp_path, name,
              {"steps": _SUB, "token": "persistent:pipelines/x/tok"})
    ch = _chapter(f"lock/{name}")

    pf = load_pipeline_file(ch, tmp_path)
    # 跨边界值解析成 TokenStr（构造即校验）
    assert isinstance(pf.token, TokenStr)
    assert pf.token.prefix == "pipelines/x"
    assert len(pf.steps) == 3


def test_load_object_form_bad_token_is_none(tmp_path: Path):
    """形态非法的 token（无 kind 前缀）按"无凭证"处理，不炸读取。"""
    name = "pipeline-e.json"
    _write_ph(tmp_path, name, {"steps": _SUB, "token": "pipelines/x/tok"})
    ch = _chapter(f"lock/{name}")

    pf = load_pipeline_file(ch, tmp_path)
    assert pf.token is None


# --------------------------------------------------------------------------- #
# 派生最小权限
# --------------------------------------------------------------------------- #

def test_derive_pipeline_token_is_minimal():
    parent = _parent_token(["json://assets/sources/x:y/**", "get://content/**"])
    tok = derive_pipeline_token(
        parent,
        ["json://assets/sources/x:y/constants.json", "get://secret/**"],
        zone="pipelines/abc", note="placeholder pipeline")
    assert tok

    sec = Session.current().security
    info = sec.lookup(tok)
    assert info is not None
    assert info.kind is TokenKind.PERSISTENT
    assert info.prefix.startswith("pipelines/abc")

    # 父已授权且本项在范围内的放行；其余一律拒绝
    assert sec.check(
        tok, "json://assets/sources/x:y/constants.json") is None
    assert sec.check(tok, "get://secret/") is not None
    assert sec.check(tok, "open://assets/sources/x:y/") is not None


def test_derive_pipeline_token_no_parent_is_none():
    assert derive_pipeline_token(None, ["get://content/**"],
                                 zone="pipelines/abc") is None
    # 边界丢掉的文本（TokenStr.of → None）同样按"无凭证"处理
    assert derive_pipeline_token(TokenStr.of("bad-format-token"),
                                 ["get://content/**"],
                                 zone="pipelines/abc") is None


def test_derive_pipeline_token_nothing_granted_is_none():
    parent = _parent_token(["get://content/**"])
    assert derive_pipeline_token(parent, ["open://assets/**"],
                                 zone="pipelines/abc") is None


def test_required_uri_permissions_templates_ns_name():
    m = Module(
        manifest=ModuleManifest(
            id="m", io={},
            parallel=ParallelPolicy(mode="raw"),
            uri_permissions=("json://assets/sources/{ns}:{name}/constants.json",
                             "get://assets/**")),
        run=lambda b, c: None,
    )
    assert required_uri_permissions([(m, {})], "lgqm.halu.lu", "lzjluzijie") == (
        "json://assets/sources/lgqm.halu.lu:lzjluzijie/constants.json",
        "get://assets/**")

    # name 为空 → 依赖 {name} 的项被丢弃
    assert required_uri_permissions([(m, {})], "builtin", "") == ("get://assets/**",)


# --------------------------------------------------------------------------- #
# run_subpipeline 注入 token
# --------------------------------------------------------------------------- #

def test_run_subpipeline_injects_token(tmp_path: Path, monkeypatch):
    from lectora.components.pipeline import steps as st

    seen: dict = {}

    class _FakeCtx:
        def __init__(self, **kw):
            seen.update(kw)

    monkeypatch.setattr(st, "build_steps", lambda d, modules=None: [])
    monkeypatch.setattr(st, "run_steps", lambda *a, **k: None)
    monkeypatch.setattr(st, "ModuleContext", _FakeCtx)

    tok = TokenStr("persistent:pipelines/x/tok")
    run_subpipeline([{"module": "get-web", "params": {}}], "A/1",
                    VFS(tmp_path), make_registry(), token=tok)

    assert seen["access_token"] == tok
    assert isinstance(seen["access_token"], TokenStr)
    assert seen["work_dir"] == "A/1"


# --------------------------------------------------------------------------- #
# create-placeholder：写盘时派生并存进概念文件
# --------------------------------------------------------------------------- #

def _ctx(lock_dir: Path, token: Optional[TokenLike], **kw) -> ModuleContext:
    return ModuleContext(
        vfs=VFS(lock_dir.parent / "content"), http=default_http(),
        registry=make_registry(),
        progress=NullSink(), retry=RetryPolicy(max_times=1, delay=0.0),
        log=logging.getLogger("test.pipeline"), lock_dir=lock_dir,
        source_ns="lgqm.halu.lu", source_name="lzjluzijie",
        access_token=token, **kw)


def _meta_group(*elems: dict) -> BundleGroup[dict]:
    """placeholder-meta 组：每项一条描述，kind 落在项上。"""
    return BundleGroup(
        items=[Bundle(data=e, meta={"kind": B.BUILTIN_PLACEHOLDER_META})
               for e in elems],
        meta={"kind": B.BUILTIN_PLACEHOLDER_META})


def _run_create(items: list[dict], ctx: ModuleContext,
                pipeline: Optional[list] = None) -> list:
    """paths 记录 → placeholder-meta 元素（每条自带 pipeline 与 param）。"""
    elems = [{
        "pipeline": pipeline or _SUB,
        "param": {0: {"url": rec.get("link") or ""}},
        "chapter": Chapter.from_raw(f"{i:04d}", "---\ntitle: x\n---\n"),
    } for i, rec in enumerate(items, 1)]
    group = BundleGroup(
        items=[Bundle(data=e, meta={"kind": B.BUILTIN_PLACEHOLDER_META})
               for e in elems],
        meta={"kind": B.BUILTIN_PLACEHOLDER_META})
    out = CREATE_PLACEHOLDER.run(group, ctx)
    assert isinstance(out, BundleGroup)     # create-placeholder 固定产出章节组
    return [b.data for b in out.items]


def _patch_module(monkeypatch, uri_permissions: tuple[str, ...]) -> None:
    from lectora.components.pipeline import steps as st

    m = Module(manifest=ModuleManifest(id="fake", io={},
                                       parallel=ParallelPolicy(mode="raw"),
                                       uri_permissions=uri_permissions),
               run=lambda b, c: None)
    monkeypatch.setattr(st, "build_steps",
                        lambda d, modules=None: [(m, {})])


def test_create_placeholder_derives_token(tmp_path: Path, monkeypatch):
    _patch_module(monkeypatch,
                  ("json://assets/sources/{ns}:{name}/constants.json",
                   "get://content/**"))

    parent = _parent_token(
        ["json://assets/sources/lgqm.halu.lu:lzjluzijie/**", "get://content/**"])
    data_dir = tmp_path / "data"
    ctx = _ctx(data_dir / "lock", parent)

    chapters = _run_create([{"link": "https://example.com/x"}], ctx)
    assert chapters[0].meta["pipeline"].startswith("lock/pipeline-")

    pf = load_pipeline_file(chapters[0], data_dir)
    assert pf.steps and pf.token

    sec = Session.current().security
    assert sec.lookup(pf.token) is not None
    assert sec.check(
        pf.token,
        "json://assets/sources/lgqm.halu.lu:lzjluzijie/constants.json") is None
    assert sec.check(
        pf.token, "json://assets/sources/other:src/constants.json") is not None


def test_create_placeholder_without_token_keeps_list_form(tmp_path: Path,
                                                          monkeypatch):
    _patch_module(monkeypatch,
                  ("json://assets/sources/{ns}:{name}/constants.json",))

    data_dir = tmp_path / "data"
    ctx = _ctx(data_dir / "lock", None)

    chapters = _run_create([{"link": "https://example.com/x"}], ctx)
    pf = load_pipeline_file(chapters[0], data_dir)

    assert pf.token is None
    raw = json.loads((data_dir / chapters[0].meta["pipeline"])
                     .read_text(encoding="utf-8"))
    assert isinstance(raw, list)


def test_create_placeholder_no_uri_needs_no_token(tmp_path: Path,
                                                  monkeypatch):
    """步骤不声明 uri_permissions → 不签发凭证（保持无 token 老形态）。"""
    _patch_module(monkeypatch, ())

    data_dir = tmp_path / "data"
    parent = _parent_token(["get://content/**"])
    ctx = _ctx(data_dir / "lock", parent)

    chapters = _run_create([{"link": "https://example.com/x"}], ctx)
    pf = load_pipeline_file(chapters[0], data_dir)

    assert pf.token is None
    assert pf.steps


def test_create_placeholder_shares_file_by_definition(tmp_path: Path,
                                                      monkeypatch):
    """同一份定义给多条 → 只落一份文件、共用同一路径。"""
    _patch_module(monkeypatch, ())
    data_dir = tmp_path / "data"
    ctx = _ctx(data_dir / "lock", None)

    chapters = _run_create([{"link": "https://a/1"}, {"link": "https://a/2"}],
                           ctx)

    assert chapters[0].meta["pipeline"] == chapters[1].meta["pipeline"]
    assert len(list((data_dir / "lock").glob("pipeline-*.json"))) == 1


def test_create_placeholder_separate_files_per_definition(tmp_path: Path,
                                                          monkeypatch):
    """不同定义 → 各落一份文件。"""
    _patch_module(monkeypatch, ())
    data_dir = tmp_path / "data"
    ctx = _ctx(data_dir / "lock", None)

    first = _run_create([{"link": "https://a/1"}], ctx)
    second = _run_create([{"link": "https://a/2"}], ctx,
                         pipeline=["get-web", "update-library"])

    assert first[0].meta["pipeline"] != second[0].meta["pipeline"]
    assert len(list((data_dir / "lock").glob("pipeline-*.json"))) == 2


def test_create_placeholder_keeps_param_as_is(tmp_path: Path, monkeypatch):
    """param 原样进 front matter，模块不解释键口径。"""
    _patch_module(monkeypatch, ())
    data_dir = tmp_path / "data"
    ctx = _ctx(data_dir / "lock", None)
    param = {"get-web": {"url": "https://example.com/x"}}

    out = CREATE_PLACEHOLDER.run(_meta_group(
        {"pipeline": _SUB, "param": param,
         "chapter": Chapter.from_raw("0001", "---\ntitle: x\n---\n")}), ctx)

    assert isinstance(out, BundleGroup)
    assert out.items[0].data.meta["pipeline_params"] == param


def test_create_placeholder_omits_empty_param(tmp_path: Path, monkeypatch):
    """没有参数 → 不写 pipeline_params 键。"""
    _patch_module(monkeypatch, ())
    data_dir = tmp_path / "data"
    ctx = _ctx(data_dir / "lock", None)

    out = CREATE_PLACEHOLDER.run(_meta_group(
        {"pipeline": _SUB, "param": {},
         "chapter": Chapter.from_raw("0001", "---\ntitle: x\n---\n")}), ctx)

    assert isinstance(out, BundleGroup)
    assert "pipeline_params" not in out.items[0].data.meta
