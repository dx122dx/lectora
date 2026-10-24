# -*- coding: utf-8 -*-
"""覆盖表端到端：``config.snapshot.overrides``（默认 ``data/overrides/``）→ 命令。

- **source**：``--info`` 可见覆盖后的最终值；``--update`` 把覆盖带进 src_dicts；
  命令行 ``--override`` 后于文件覆盖（同 path 命令行胜）；覆盖表语法错 → 退出 1。
- **export**：文件覆盖 → 命令行覆盖；``fmt_override`` 只在有覆盖时传给
  ``export()``（无覆盖传 None）。
- **pipeline**：``load_pipeline_file`` 叠加 pipeline 覆盖（hash 精确 / 通配 /
  其它目标 skip）；覆盖目录优先取 ``config.snapshot.overrides``。
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.cli._overrides import _override_type
from src.cli.commands.export import cmd_export
from src.cli.commands.sources import cmd_sources
from src.core.config import AppConfig
from src.core.types import Chapter
from src.pipeline.steps import load_pipeline_file


# --------------------------------------------------------------------------- #
# 夹具 / 工具
# --------------------------------------------------------------------------- #

def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """一个源 + 一个导出格式（与 AppConfig 的默认布局一致）。"""
    _write_json(tmp_path / "data" / "sources.json", [
        {"id": "demo", "path": "Demo", "pipeline": [
            {"module": "builtin:get-repo", "params": {"strategy": "api"}}]},
    ])
    _write_json(tmp_path / "data" / "exports.json", [
        {"id": "builtin:docx", "pipeline": [
            {"module": "builtin:docx-render", "params": {"size_pt": 12}}]},
    ])
    return tmp_path


def _run_sources(config: AppConfig, *, names=(), cmd="info", jobs=None,
                 override=()) -> None:
    args = argparse.Namespace(names=list(names), sources_cmd=cmd,
                              jobs=jobs, override=list(override),
                              plugin_registry=None)
    cmd_sources(args, config)


def _code_sources(config: AppConfig, **kw) -> int:
    with pytest.raises(SystemExit) as e:
        _run_sources(config, **kw)
    return int(e.value.code or 0)


def _patch_update(monkeypatch, calls: dict) -> None:
    """把更新路径上的重活全部换掉：不触网、不写盘、不建环境。"""
    import src.cli.commands.sources as mod

    def fake_update(src_dicts, vfs, *, jobs, lock_dir, registry):
        calls["src_dicts"] = src_dicts
        return {s["id"]: (1, 2, None) for s in src_dicts}

    def fake_env(cfg, lib=None, *, plugin_registry=None):
        return SimpleNamespace(
            vfs=object(), lock_dir=cfg.data_dir / "lock",
            plugin_registry=plugin_registry)

    monkeypatch.setattr(mod, "update_sources", fake_update)
    monkeypatch.setattr(mod, "ensure_root_index", lambda vfs: None)
    monkeypatch.setattr(mod, "install_app_context",
                        lambda ctx: calls.setdefault("ctx", ctx))
    monkeypatch.setattr(mod, "write_index_if_missing", lambda s, vfs: None)
    monkeypatch.setattr(mod, "load_lib",
                        lambda cfg, reg=None: SimpleNamespace(
                            collect=lambda sel: []))
    monkeypatch.setattr(mod, "Library", lambda cfg: None)
    monkeypatch.setattr(mod, "AppContext",
                        SimpleNamespace(from_config=fake_env,
                                        current=lambda: calls.get("ctx")))


def _pipeline_strategy(config: AppConfig, monkeypatch) -> object:
    calls: dict = {}
    _patch_update(monkeypatch, calls)
    _run_sources(config, cmd="update")
    (d,) = calls["src_dicts"]
    return d["pipeline"][0]["params"]


# --------------------------------------------------------------------------- #
# source 链
# --------------------------------------------------------------------------- #

def test_file_override_visible_in_info(project: Path, capsys):
    _write_json(project / "data" / "overrides" / "tuning.json", [
        "source/demo@builtin:get-repo$strategy=tarball"])
    _run_sources(AppConfig(root=project), names=["demo"])
    out = capsys.readouterr().out
    assert "tarball" in out
    assert "'strategy': 'api'" not in out


def test_file_override_applied_to_update(project: Path, monkeypatch):
    _write_json(project / "data" / "overrides" / "a.json", [
        "source/demo@builtin:get-repo$strategy=tarball"])
    assert _pipeline_strategy(AppConfig(root=project), monkeypatch) \
        == {"strategy": "tarball"}


def test_cli_override_wins_over_file(project: Path, monkeypatch):
    _write_json(project / "data" / "overrides" / "a.json", [
        "source/demo@builtin:get-repo$strategy=tarball"])
    calls: dict = {}
    _patch_update(monkeypatch, calls)
    _run_sources(AppConfig(root=project), cmd="update",
                 override=[_override_type(
                     "demo@builtin:get-repo$strategy=api2")])
    (d,) = calls["src_dicts"]
    assert d["pipeline"][0]["params"]["strategy"] == "api2"


def test_unknown_target_warns_but_continues(project: Path, monkeypatch,
                                            caplog):
    caplog.set_level(logging.WARNING, logger="reader.pipeline.overrides")
    _write_json(project / "data" / "overrides" / "a.json", [
        "source/nope@builtin:get-repo$strategy=tarball"])
    assert _pipeline_strategy(AppConfig(root=project), monkeypatch) \
        == {"strategy": "api"}                       # 未生效但不中断
    assert any("未找到" in r.getMessage() for r in caplog.records)


def test_bad_override_file_exits_1(project: Path, capsys):
    _write_json(project / "data" / "overrides" / "a.json", {"not": "a list"})
    assert _code_sources(AppConfig(root=project)) == 1
    assert "覆盖表错误" in capsys.readouterr().err


def test_broken_json_in_override_dir_exits_1(project: Path, capsys):
    p = project / "data" / "overrides" / "a.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{ not json", encoding="utf-8")
    assert _code_sources(AppConfig(root=project)) == 1
    assert "覆盖表错误" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# export 链
# --------------------------------------------------------------------------- #

def _patch_export(monkeypatch, calls: dict) -> None:
    import src.cli.commands.export as mod

    def fake_export(task, _lib, _targets, _fmt, _opts, *, name="",
                    token=None, fmt_override=None):
        calls["fmt_override"] = fmt_override
        return []

    monkeypatch.setattr(mod, "export_task", fake_export)
    monkeypatch.setattr(mod, "_expand_targets",
                        lambda lib, specs: [{"path": "", "kind": "dir"}])
    monkeypatch.setattr(mod, "app_runtime_token", lambda: None)


def _export_args(**kw) -> argparse.Namespace:
    base = dict(format="builtin:docx", spec=[""], output=None, name="",
                override=[], font=None, size=None, line_height=None,
                page_size=None, margin_top=None, margin_bottom=None,
                margin_left=None, margin_right=None, encoding=None,
                no_header=False, no_page_numbers=False, warm_images=None,
                plugin_registry=None)
    base.update(kw)
    return argparse.Namespace(**base)


def test_export_file_override(project: Path, monkeypatch):
    calls: dict = {}
    _patch_export(monkeypatch, calls)
    _write_json(project / "data" / "overrides" / "e.json", [
        "export/builtin:docx@builtin:docx-render$size_pt=10"])
    cmd_export(_export_args(), AppConfig(root=project))
    fmt = calls["fmt_override"]
    assert fmt is not None
    assert fmt["pipeline"][0]["params"]["size_pt"] == 10


def test_export_cli_override_wins(project: Path, monkeypatch):
    calls: dict = {}
    _patch_export(monkeypatch, calls)
    _write_json(project / "data" / "overrides" / "e.json", [
        "export/builtin:docx@builtin:docx-render$size_pt=10"])
    cmd_export(
        _export_args(override=[_override_type(
            "builtin:docx@builtin:docx-render$size_pt=8")]),
        AppConfig(root=project))
    assert calls["fmt_override"]["pipeline"][0]["params"]["size_pt"] == 8


def test_export_without_overrides_passes_none(project: Path, monkeypatch):
    calls: dict = {}
    _patch_export(monkeypatch, calls)
    cmd_export(_export_args(), AppConfig(root=project))
    assert calls["fmt_override"] is None


# --------------------------------------------------------------------------- #
# pipeline 链（占位符）
# --------------------------------------------------------------------------- #

def _write_pipeline(data_dir: Path, name: str, steps: list) -> None:
    _write_json(data_dir / "lock" / name, steps)


def _chapter(name: str) -> Chapter:
    return Chapter(rel="", meta={"pipeline": f"lock/{name}"})


def test_pipeline_override_applied(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_pipeline(data_dir, "pipeline-abc.json",
                    [{"module": "builtin:get-repo",
                      "params": {"strategy": "api"}}])
    _write_json(data_dir / "overrides" / "p.json", [
        "pipeline/abc@builtin:get-repo$strategy=tarball"])

    pf = load_pipeline_file(_chapter("pipeline-abc.json"), data_dir)
    assert pf.steps[0]["params"]["strategy"] == "tarball"


def test_pipeline_override_wildcard(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_pipeline(data_dir, "pipeline-abc.json",
                    [{"module": "builtin:get-repo", "params": {}}])
    _write_json(data_dir / "overrides" / "p.json", ["pipeline/*$force=true"])

    pf = load_pipeline_file(_chapter("pipeline-abc.json"), data_dir)
    assert pf.steps[0]["params"]["force"] is True


def test_pipeline_override_other_target_skipped(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_pipeline(data_dir, "pipeline-abc.json",
                    [{"module": "builtin:get-repo", "params": {}}])
    _write_pipeline(data_dir, "pipeline-zzz.json",
                    [{"module": "builtin:get-repo", "params": {}}])
    _write_json(data_dir / "overrides" / "p.json", ["pipeline/zzz$force=true"])

    pf = load_pipeline_file(_chapter("pipeline-abc.json"), data_dir)
    assert pf.steps[0]["params"] == {}                 # 目标存在但不匹配 → skip


def test_pipeline_override_uses_appctx_dir(tmp_path: Path, app_env):
    """覆盖目录优先取 ``config.snapshot.overrides``。"""
    data_dir = tmp_path / "data"
    _write_pipeline(data_dir, "pipeline-abc.json",
                    [{"module": "builtin:get-repo", "params": {}}])
    _write_json(data_dir / "overrides" / "p.json", ["pipeline/abc$force=false"])
    alt = tmp_path / "alt-overrides"
    _write_json(alt / "p.json", ["pipeline/abc$force=true"])

    config = AppConfig(root=tmp_path)
    config.snapshot.overrides = alt
    app_env(config=config, content=tmp_path / "content",
            data=data_dir, assets=tmp_path / "assets")

    pf = load_pipeline_file(_chapter("pipeline-abc.json"), data_dir)
    assert pf.steps[0]["params"]["force"] is True      # alt 目录生效


def test_pipeline_override_broken_file_raises(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_pipeline(data_dir, "pipeline-abc.json",
                    [{"module": "builtin:get-repo", "params": {}}])
    _write_json(data_dir / "overrides" / "p.json", {"bad": "shape"})

    with pytest.raises(Exception, match="顶层必须是数组"):
        load_pipeline_file(_chapter("pipeline-abc.json"), data_dir)
