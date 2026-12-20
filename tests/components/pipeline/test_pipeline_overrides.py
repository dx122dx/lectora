# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""覆盖引擎：规则解析 / 匹配 / 应用（overrides.py）与目录加载（state.py）。

要点：两种规则形态（点赋值 / replace）、category 解析与上下文补齐、
逗号列表与切分、`!` 废弃、对象键校验、五形态匹配（含裸名唯一性）、三入口 apply、
目录合并与签名缓存、告警去重、语法错 fail-fast。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, cast

import pytest

from lectora.components.config import ConfigError
from lectora.components.config.contracts import PipelineStepRaw
from lectora.components.catalog import FormatItem, SourceInfo, UpdatePolicy
from lectora.utils.identifier import Identifier, match_names
from lectora.components.pipeline.overrides import (OverrideError, Selector,
                                    apply_format_rules, apply_pipeline_rules,
                                    apply_source_rules,
                                    parse_rule, parse_scalar, parse_selector)
from lectora.components.pipeline.state import Pipeline


def _pipe(tmp_path: Path, overrides: Path | None = None) -> Pipeline:
    """只关心覆盖目录的 ``Pipeline``（锁目录给个空位即可）。"""
    return Pipeline(overrides if overrides is not None else tmp_path,
                    tmp_path / "lock")


# --------------------------------------------------------------------------- #
# 解析：selector
# --------------------------------------------------------------------------- #

def test_selector_str_basic():
    sel = parse_selector("source/sc@get-repo")
    assert sel == Selector(categories=("source",),
                           targets=("sc",), modules=("get-repo",))


def test_selector_str_commas_and_wildcards():
    sel = parse_selector("source,pipeline/a,*:bare@m1,m2")
    assert sel.categories == ("source", "pipeline")
    assert sel.targets == ("a", "*:bare")
    assert sel.modules == ("m1", "m2")


def test_selector_str_star_means_unbounded():
    sel = parse_selector("pipeline/*$x=1".partition("$")[0])
    assert sel.targets is None
    sel = parse_selector("pipeline/*@*")
    assert sel.targets is None and sel.modules is None


def test_selector_str_unknown_category():
    with pytest.raises(OverrideError, match="未知 category"):
        parse_selector("nope/sc")


def test_selector_without_category_is_unspecified():
    """命令行可省类别（由命令上下文补）；文件形态由 ``Pipeline.rules`` 拒绝。"""
    assert parse_selector("sc").categories == ()
    assert parse_selector({"module": "m"}).categories == ()


def test_selector_str_default_category():
    sel = parse_selector("sc", default_category="export")
    assert sel.categories == ("export",)


def test_selector_str_empty_item():
    with pytest.raises(OverrideError, match="空项"):
        parse_selector("source/a,,b")
    with pytest.raises(OverrideError, match="空项"):
        parse_selector("source/a,")


def test_selector_str_bang_rejected():
    with pytest.raises(OverrideError, match="不再支持"):
        parse_selector("sc!path")


def test_selector_dict_does_not_infer_category():
    """对象 selector 不按字段组合猜类别；没有上下文就是「未指定」。"""
    sel = parse_selector({"identifier": "sc", "module": "get-repo"})
    assert sel.categories == ()
    assert sel.targets == ("sc",) and sel.modules == ("get-repo",)


def test_selector_dict_category_from_context():
    sel = parse_selector({"identifier": "sc"}, default_category="export")
    assert sel.categories == ("export",)


def test_selector_dict_null_identifier_stays_unspecified():
    """``identifier`` 写空/``null`` 不得被当成「source + 全选目标」。"""
    sel = parse_selector({"identifier": None})
    assert sel.categories == () and sel.targets is None


def test_rules_requires_category(tmp_path: Path):
    d = tmp_path / "o"
    d.mkdir()
    _write(d, "a.json", [{"selector": {"module": "m"},
                          "path": "k", "value": 1}])
    with pytest.raises(ConfigError, match="category"):
        _pipe(tmp_path, d).rules()


def test_selector_dict_rejects_top_level_keys():
    with pytest.raises(OverrideError, match="属规则顶层"):
        parse_selector({"identifier": "sc", "path": "base_url"})


def test_selector_dict_unknown_key():
    with pytest.raises(OverrideError, match="不认识的键"):
        parse_selector({"category": "source", "sources": "sc"})


# --------------------------------------------------------------------------- #
# 解析：规则
# --------------------------------------------------------------------------- #

def test_rule_str_point_assign():
    rule = parse_rule("source/sc@get-repo$strategy=tarball")
    assert rule.path == ("strategy",)
    assert rule.value == "tarball"
    assert rule.selector.targets == ("sc",)


def test_rule_str_commas_and_value_types():
    rule = parse_rule("source,pipeline/a,*:bare$retry.max_times=100")
    assert rule.selector.categories == ("source", "pipeline")
    assert rule.selector.targets == ("a", "*:bare")
    assert rule.selector.modules is None
    assert rule.path == ("retry", "max_times")
    assert rule.value == 100


def test_rule_str_requires_dollar():
    with pytest.raises(OverrideError, match=r"缺少 '\$'"):
        parse_rule("source/sc=1")


def test_rule_path_rejects_params_prefix():
    with pytest.raises(OverrideError, match="params"):
        parse_rule('{"selector": "source/sc@get-repo", '
                   '"path": "params.strategy", "value": 1}')


def test_rule_selector_str_with_top_value():
    rule = parse_rule({"selector": "source/sc@get-repo$strategy",
                       "value": "tarball"})
    assert rule.path == ("strategy",)
    assert rule.value == "tarball"


def test_rule_path_given_twice():
    with pytest.raises(OverrideError, match="两次"):
        parse_rule({"selector": "source/sc$strategy", "path": "other",
                    "value": 1})


def test_rule_object_requires_path_or_replace():
    with pytest.raises(OverrideError, match="需要 path"):
        parse_rule({"selector": "source/sc@get-repo"})
    with pytest.raises(OverrideError, match="需要 value"):
        parse_rule({"selector": "source/sc$strategy"})


def test_rule_object_unknown_key():
    with pytest.raises(OverrideError, match="不认识的键"):
        parse_rule({"selector": "source/sc$strategy", "value": 1, "extra": 2})


def test_rule_replace_forms():
    rule = parse_rule({"selector": {"category": "source", "identifier": "scan"},
                       "replace": {"name": "new:scan",
                                   "params": {"a": 1}}})
    assert rule.replace == {"name": "new:scan", "params": {"a": 1}}
    assert rule.path is None

    only_name = parse_rule({"selector": {"category": "source",
                                         "identifier": "x"},
                            "replace": {"name": "y"}})
    assert only_name.replace == {"name": "y"}


def test_rule_replace_conflicts_and_unknown_keys():
    with pytest.raises(OverrideError, match="互斥"):
        parse_rule({"selector": {"category": "source", "identifier": "x"},
                    "replace": {"name": "y"}, "path": "a", "value": 1})
    with pytest.raises(OverrideError, match="只允许"):
        parse_rule({"selector": {"category": "source", "identifier": "x"},
                    "replace": {"mod": "y"}})
    with pytest.raises(OverrideError, match="不能再给 replace"):
        parse_rule({"selector": "source/sc@m$p", "replace": {"name": "y"}})


@pytest.mark.parametrize(("text", "want"), [
    ("true", True), ("false", False), ("null", None), ("none", None),
    ("16", 16), ("1.5", 1.5), ("tarball", "tarball"),
])
def test_parse_scalar(text, want):
    assert parse_scalar(text) == want


# --------------------------------------------------------------------------- #
# 匹配五形态
# --------------------------------------------------------------------------- #

_NAMES = ["lgqm.halu.lu:sc", "lgqm.halu.lu:lzjluzijie", "sudugu:605"]


def test_match_all_and_wildcards():
    assert match_names(None, _NAMES) == (_NAMES, None)
    assert match_names(("*",), _NAMES)[0] == _NAMES
    assert match_names(("lgqm.halu.lu:*",), _NAMES)[0] == _NAMES[:2]
    assert match_names(("*:605",), _NAMES)[0] == ["sudugu:605"]
    assert match_names(("sudugu:605",), _NAMES)[0] == ["sudugu:605"]


def test_match_bare_unique_and_builtin_priority():
    assert match_names(("sc",), _NAMES)[0] == ["lgqm.halu.lu:sc"]
    both = ["builtin:sc", "plug:sc"]
    assert match_names(("sc",), both)[0] == ["builtin:sc"]


def test_match_bare_ambiguous_is_miss():
    hits, reason = match_names(("sc",), ["a:sc", "b:sc"])
    assert hits == []
    assert reason is not None and "命中多个" in reason


def test_match_missing_reports_reason():
    hits, reason = match_names(("nope",), _NAMES)
    assert hits == []
    assert reason is not None and "未找到" in reason


# --------------------------------------------------------------------------- #
# 应用：pipeline
# --------------------------------------------------------------------------- #

def _pipeline_steps() -> list[PipelineStepRaw]:
    return [{"module": "builtin:get-repo", "params": {"strategy": "api"}},
            {"module": "builtin:update-library", "params": {}}]


def _step_dicts(steps: list[PipelineStepRaw]) -> list[dict[str, Any]]:
    """步骤已规范化成 dict（``apply_pipeline_rules`` 的产出形态）。"""
    assert all(isinstance(it, dict) for it in steps)
    return cast(list[dict[str, Any]], steps)


def test_apply_pipeline_point_assign():
    steps = _pipeline_steps()
    rules = [parse_rule("pipeline/abc@builtin:get-repo$strategy=tarball")]
    out = apply_pipeline_rules(steps, rules, pipeline_name="abc",
                              all_names=("abc",))
    assert _step_dicts(out)[0]["params"]["strategy"] == "tarball"
    assert _step_dicts(steps)[0]["params"]["strategy"] == "api"   # 不改入参


def test_apply_pipeline_digit_index_and_nesting():
    steps = _pipeline_steps()
    rules = [parse_rule("pipeline/abc@0$retry.max_times=100")]
    out = apply_pipeline_rules(steps, rules, pipeline_name="abc",
                              all_names=("abc",))
    assert _step_dicts(out)[0]["params"]["retry"]["max_times"] == 100


def test_apply_pipeline_all_modules():
    steps = _pipeline_steps()
    rules = [parse_rule("pipeline/abc$force=true")]
    out = apply_pipeline_rules(steps, rules, pipeline_name="abc",
                              all_names=("abc",))
    assert all(it["params"]["force"] is True for it in _step_dicts(out))


def test_apply_pipeline_replace():
    steps: list[PipelineStepRaw] = [
        {"module": "builtin:scan-html", "params": {"url": "u"}}]
    rules = [parse_rule({"selector": {"category": "pipeline",
                                      "identifier": "abc",
                                      "module": "builtin:scan-html"},
                         "replace": {"name": "some:new", "params": {"x": 1}}})]
    out = apply_pipeline_rules(steps, rules, pipeline_name="abc",
                              all_names=("abc",))
    assert _step_dicts(out)[0]["module"] == "some:new"
    assert _step_dicts(out)[0]["params"] == {"x": 1}


def test_apply_pipeline_other_target_is_skip(caplog):
    caplog.set_level(logging.WARNING, logger="reader.pipeline.overrides")
    steps = _pipeline_steps()
    rules = [parse_rule("pipeline/other@0$x=1")]
    out = apply_pipeline_rules(steps, rules, pipeline_name="abc",
                              all_names=("abc", "other"))
    assert _step_dicts(out)[0]["params"] == {"strategy": "api"}
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_apply_pipeline_unknown_target_warns(caplog):
    caplog.set_level(logging.WARNING, logger="reader.pipeline.overrides")
    rules = [parse_rule("pipeline/nope@0$x=1")]
    apply_pipeline_rules(_pipeline_steps(), rules, pipeline_name="abc",
                         all_names=("abc",))
    warns = [r for r in caplog.records if r.levelno == logging.WARNING
             and r.name == "reader.pipeline.overrides"]
    assert len(warns) == 1
    assert "未找到" in warns[0].getMessage()


def test_apply_pipeline_module_miss_warns(caplog):
    caplog.set_level(logging.WARNING, logger="reader.pipeline.overrides")
    rules = [parse_rule("pipeline/abc@nope$x=1")]
    out = apply_pipeline_rules(_pipeline_steps(), rules, pipeline_name="abc",
                               all_names=("abc",))
    assert _step_dicts(out)[0]["params"] == {"strategy": "api"}
    assert any("module" in r.getMessage()
               for r in caplog.records if r.levelno == logging.WARNING)


def test_warning_dedup(caplog, tmp_path: Path):
    caplog.set_level(logging.WARNING, logger="reader.pipeline.overrides")
    rule = parse_rule("pipeline/abc@nope$x=1", where="t.json[0]")
    pipe = _pipe(tmp_path)
    for _ in range(3):
        apply_pipeline_rules(_pipeline_steps(), [rule], pipeline_name="abc",
                             all_names=("abc",), warn=pipe.warn)
    warns = [r for r in caplog.records if r.levelno == logging.WARNING
             and r.name == "reader.pipeline.overrides"]
    assert len(warns) == 1


# --------------------------------------------------------------------------- #
# 应用：source / export
# --------------------------------------------------------------------------- #

def _source(name: str, pipeline: list, *, namespace: str = "builtin",
            path: str = "") -> SourceInfo:
    return SourceInfo(id=name, description="", path=path or name,
                      method={}, pipeline=pipeline, parallel=None,
                      namespace=namespace)


def _steps(src: SourceInfo) -> list:
    """源的管线步骤（``SourceInfo.pipeline`` 可空 → 空列表兜底）。"""
    return src.pipeline or []


def _fmt_steps(fmt: FormatItem) -> list[dict]:
    """格式的管线步骤：``pipeline`` 可空、步骤可为裸模块名 → 只留 dict。"""
    return [s for s in (fmt.get("pipeline") or []) if isinstance(s, dict)]


def test_apply_source_rules_point_assign():
    src = _source("sc", _pipeline_steps(), namespace="lgqm.halu.lu")
    rules = [parse_rule(
        "source/lgqm.halu.lu:sc@builtin:get-repo$strategy=tarball")]
    out = apply_source_rules([src], rules, all_names=["lgqm.halu.lu:sc"])
    assert _steps(out[0])[0]["params"]["strategy"] == "tarball"
    assert _steps(src)[0]["params"]["strategy"] == "api"


def test_apply_source_rules_namespace_wildcard():
    a = _source("a", _pipeline_steps(), namespace="ns1")
    b = _source("b", _pipeline_steps(), namespace="ns2")
    rules = [parse_rule("source/ns1:*$force=true")]
    out = apply_source_rules([a, b], rules)
    assert _steps(out[0])[0]["params"]["force"] is True
    assert _steps(out[1])[0]["params"] == {"strategy": "api"}


def test_apply_source_rules_module_miss_is_silent(caplog):
    """单个源没有该模块是正常的：静默跳过（模块存在性按源集合判定）。"""
    caplog.set_level(logging.WARNING, logger="reader.pipeline.overrides")
    a = _source("a", [{"module": "builtin:get-repo", "params": {}}],
                namespace="ns")
    b = _source("b", [{"module": "sudugu:get-book", "params": {}}],
                namespace="ns")
    rules = [parse_rule("source/ns:*@sudugu:get-book$book_id=1")]
    out = apply_source_rules([a, b], rules)
    assert _steps(out[0])[0]["params"] == {}            # a 没有该模块 → 跳过
    assert _steps(out[1])[0]["params"] == {"book_id": 1}
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_apply_source_rules_unknown_module_warns(caplog):
    """模块名在源集合里都不存在（写错了）→ WARNING。"""
    caplog.set_level(logging.WARNING, logger="reader.pipeline.overrides")
    a = _source("a", [{"module": "builtin:get-repo", "params": {}}],
                namespace="ns")
    apply_source_rules([a], [parse_rule("source/ns:a@nope$x=1")])
    assert any("module" in r.getMessage()
               for r in caplog.records if r.levelno == logging.WARNING)


def test_apply_source_rules_keeps_other_fields():
    src = _source("a", _pipeline_steps())
    src.tags = [Identifier.builtin("default")]
    src.update_policy = UpdatePolicy(interval=3600.0, max_failures=2)
    src.version = 3
    rules = [parse_rule({"selector": {"category": "source", "identifier": "a",
                                      "module": "builtin:get-repo"},
                         "replace": {"params": {"only": 1}}})]
    out = apply_source_rules([src], rules, all_names=["builtin:a"])
    assert _steps(out[0])[0]["params"] == {"only": 1}
    assert out[0].path == src.path
    # 规则只改 pipeline：标签 / 策略 / 版本原样带过
    assert out[0].tags == [Identifier.builtin("default")]
    assert out[0].update_policy == UpdatePolicy(interval=3600.0, max_failures=2)
    assert out[0].version == 3


def test_apply_format_rules_only_current():
    fmt: FormatItem = {"id": "builtin:docx",
                       "pipeline": [{"module": "builtin:docx-render",
                                     "params": {}}]}
    rules = [parse_rule("export/builtin:docx@builtin:docx-render$size_pt=10"),
             parse_rule("export/builtin:epub@builtin:epub-render$x=1")]
    out = apply_format_rules(fmt, rules,
                             all_names=("builtin:docx", "builtin:epub"))
    assert _fmt_steps(out)[0]["params"] == {"size_pt": 10}
    assert _fmt_steps(fmt)[0]["params"] == {}


# --------------------------------------------------------------------------- #
# 目录加载
# --------------------------------------------------------------------------- #

def _write(dir_: Path, name: str, payload) -> Path:
    p = dir_ / name
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return p


def test_rules_merges_sorted_files(tmp_path: Path):
    d = tmp_path / "overrides"
    d.mkdir()
    _write(d, "b.json", ["source/x$k=2"])
    _write(d, "a.json", ["source/x$k=1",
                         {"selector": "source/x", "path": "m", "value": 3}])

    rules = _pipe(tmp_path, d).rules()
    assert [r.origin for r in rules] == ["a.json[0]", "a.json[1]", "b.json[0]"]
    assert rules[0].value == 1
    assert rules[1].path == ("m",)


def test_rules_missing_dir(tmp_path: Path):
    assert _pipe(tmp_path, tmp_path / "nope").rules() == []


def test_rules_bad_json(tmp_path: Path):
    d = tmp_path / "o"
    d.mkdir()
    (d / "bad.json").write_text("{ not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        _pipe(tmp_path, d).rules()


def test_rules_top_level_must_be_list(tmp_path: Path):
    d = tmp_path / "o"
    d.mkdir()
    _write(d, "a.json", {"a": 1})
    with pytest.raises(ConfigError, match="顶层必须是数组"):
        _pipe(tmp_path, d).rules()


def test_rules_rule_syntax_error_is_config_error(tmp_path: Path):
    d = tmp_path / "o"
    d.mkdir()
    _write(d, "a.json", ["source/x!m$k=1"])
    with pytest.raises(ConfigError, match="不再支持"):
        _pipe(tmp_path, d).rules()


def test_rules_caches_by_signature(tmp_path: Path, monkeypatch):
    import lectora.components.pipeline.state as mod

    d = tmp_path / "o"
    d.mkdir()
    p = _write(d, "a.json", [])
    calls: list[str] = []
    orig = mod.read_text_smart

    def _count(name, data):
        calls.append(name)
        return orig(name, data)

    monkeypatch.setattr(mod, "read_text_smart", _count)
    pipe = _pipe(tmp_path, d)
    pipe.rules()
    pipe.rules()
    assert calls == ["a.json"]                 # 命中缓存，不重复读盘

    p.write_text('["source/x$k=1"]', encoding="utf-8")   # 内容变化 → 重读
    assert len(pipe.rules()) == 1
    assert len(calls) == 2


def test_reload_drops_caches(tmp_path: Path):
    """会话重载 = 缓存与告警去重一起丢（不依赖模块级 reset）。"""
    d = tmp_path / "o"
    d.mkdir()
    _write(d, "a.json", ["source/x$k=1"])
    pipe = _pipe(tmp_path, d)
    assert len(pipe.rules()) == 1
    pipe.warn(parse_rule("source/x$k=1"), "reason")

    _write(d, "b.json", ["source/x$k=2"])
    pipe.reload()
    assert len(pipe.rules()) == 2              # 重载前只看得到签名变化
    assert pipe._warned == set()               # noqa: SLF001 —— 去重集合已清


def test_names(tmp_path: Path):
    d = tmp_path / "lock"
    d.mkdir()
    _write(d, "pipeline-abc.json", [])
    _write(d, "other.json", [])
    assert Pipeline(tmp_path / "o", d).names() == ("abc",)
    assert Pipeline(tmp_path / "o", tmp_path / "nope").names() == ()
