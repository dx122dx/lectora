# -*- coding: utf-8 -*-
"""``sources`` 子命令：list / info / update（直调 cmd_sources，不跑子进程）。

关注点：只读动作不触网也不写盘；组合冲突（名字 / 选项放错子命令）由
argparse 层拒绝，见 ``tests/test_cli_smoke.py`` 的子进程用例。
"""
from __future__ import annotations


import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.cli._main import startup_tokens
from src.cli._overrides import _override_type
from src.cli.commands.sources import cmd_sources
from src.core.config import AppConfig
from src.core.session import Session, session_scope


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #

def _write_sources(root: Path, items: list[dict]) -> None:
    data = root / "data"
    data.mkdir(exist_ok=True)
    (data / "sources.json").write_text(json.dumps(items, ensure_ascii=False),
                                       encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """两个源：一个带默认标签、一个不带（带描述 / path / 并行 / pipeline）。"""
    _write_sources(tmp_path, [
        {"id": "demo-on", "description": "默认源",
         "tags": ["builtin:default"]},
        {"id": "demo-off", "description": "非默认源",
         "path": "sub", "parallel": False, "pipeline": ["builtin:get-repo"]},
    ])
    return tmp_path


def _boom(*_a, **_kw):
    raise AssertionError("只读动作不该触网 / 不该写盘")


def _run(config: AppConfig, *, names=(), cmd="info", jobs=None, override=(),
         tag=None, out_of_date=False, force=False):
    """每次调用一个**新** Session：配置换了就是新环境，不复用上一份 ctx。"""
    sess = Session(config,
                   argparse.Namespace(names=list(names), sources_cmd=cmd,
                                      jobs=jobs, override=list(override),
                                      tag=tag, out_of_date=out_of_date,
                                      force=force),
                   configure_logging=False)
    with session_scope(sess, global_fallback=True):
        # 只有 update 需要身份：list / info 不建 SecurityManager
        token = None
        if cmd == "update":
            token, _app, _placeholder = startup_tokens(sess)
        cmd_sources(sess, token)


def _code(config: AppConfig, **kw) -> int:
    """跑一次并取退出码（失败路径用退出码表达结果）。"""
    with pytest.raises(SystemExit) as e:
        _run(config, **kw)
    return int(e.value.code or 0)


def _patch_update(monkeypatch, calls: dict) -> None:
    """把更新路径上的重活换掉：不触网、不写盘。"""
    import src.cli.commands.sources as mod

    def fake_update(src_dicts, vfs, *, jobs, lock_dir, modules,
                    parent_token=None):
        calls["src_dicts"] = src_dicts
        calls["jobs"] = jobs
        calls["lock_dir"] = lock_dir
        calls["modules"] = modules
        calls["parent_token"] = parent_token
        return {s["id"]: (1, 2, None) for s in src_dicts}

    monkeypatch.setattr(mod, "update_sources", fake_update)
    monkeypatch.setattr(mod, "ensure_root_index",
                        lambda vfs: calls.setdefault("root_index", True))
    monkeypatch.setattr(mod, "write_index_if_missing",
                        lambda s, vfs: calls.setdefault("index", []).append(s["id"]))


# --------------------------------------------------------------------------- #
# info（只读）
# --------------------------------------------------------------------------- #

class TestInfo:
    def test_info_is_readonly(self, project, monkeypatch, capsys):
        """info 只读配置：连更新 / 建根索引的入口都不许被碰到。"""
        import src.cli.commands.sources as mod
        monkeypatch.setattr(mod, "update_sources", _boom)
        monkeypatch.setattr(mod, "ensure_root_index", _boom)

        _run(AppConfig(root=project), cmd="info")
        out = capsys.readouterr().out
        # 三件套：标题用**名称**（缺省回落 id 的裸名），限定名单独一行
        assert "▸ demo-on" in out and "▸ demo-off" in out
        assert "标识    : builtin:demo-on" in out
        assert not (project / "content").exists()      # 没有顺手建目录

    def test_info_filters_by_name(self, project, capsys):
        _run(AppConfig(root=project), names=["demo-off"])
        out = capsys.readouterr().out
        assert "▸ demo-off" in out
        assert "demo-on" not in out

    def test_info_accepts_qualified_name(self, project, capsys):
        _run(AppConfig(root=project), names=["builtin:demo-on"])
        out = capsys.readouterr().out
        assert "▸ demo-on" in out
        assert "标识    : builtin:demo-on" in out

    def test_list_shows_name_or_falls_back_to_id(self, project, capsys):
        """有人读名显示名称（+ 标识）；没有则回落 id —— 不拿描述顶替。"""
        _write_sources(project, [
            {"id": "with-name", "name": "书名甲", "description": "有人读名"},
            {"id": "no-name", "description": "只有标识"}])
        _run(AppConfig(root=project), cmd="list")
        out = capsys.readouterr().out
        assert "书名甲" in out and "builtin:with-name" in out
        assert "no-name" in out            # 无 name → 回落 id

    def test_info_shows_pipeline_and_parallel(self, project, capsys):
        _run(AppConfig(root=project), names=["demo-off"])
        out = capsys.readouterr().out
        assert "pipeline" in out and "get-repo" in out
        assert "并行    : 否" in out               # 显式 false

    def test_info_parallel_unset_is_auto(self, project, capsys):
        """未写 parallel = 交给 pipeline 判定，不能显示成「否」。"""
        _run(AppConfig(root=project), names=["demo-on"])
        assert "并行    : 自动" in capsys.readouterr().out

    def test_unknown_name_exits_4(self, project, capsys):
        assert _code(AppConfig(root=project), names=["nope"]) == 4
        err = capsys.readouterr().err
        assert "未找到数据源: nope" in err
        assert err.count("未找到") == 1        # 原因与前缀重复，不再多印一遍

    def test_ambiguous_bare_name_shows_reason(self, tmp_path, capsys):
        """裸名撞多个命名空间：真正有信息量的原因要照常给出。"""
        _write_sources(tmp_path, [{"id": "ns1:dup"}, {"id": "ns2:dup"}])
        assert _code(AppConfig(root=tmp_path), names=["dup"]) == 4
        err = capsys.readouterr().err
        assert "未找到数据源: dup" in err
        assert "多个命名空间" in err

    def test_no_sources_configured(self, tmp_path):
        (tmp_path / "data").mkdir()
        _run(AppConfig(root=tmp_path), cmd="info")       # no-op，不退出


# --------------------------------------------------------------------------- #
# list
# --------------------------------------------------------------------------- #

class TestList:
    def test_lists_all_with_marks(self, project, capsys):
        _run(AppConfig(root=project), cmd="list")
        out = capsys.readouterr().out
        assert "已配置数据源（2 个）" in out
        assert "builtin:demo-on" in out and "builtin:demo-off" in out
        assert "builtin:default" in out          # 有标签的源列出标签
        assert "—" in out                        # 无标签用破折号
        assert "path: ." in out and "path: sub" in out

    def test_list_does_not_build_env(self, project, capsys):
        """只读命令停在配置层：不建 VFS、不建安全管理器。"""
        sess = Session(AppConfig(root=project),
                       argparse.Namespace(names=[], sources_cmd="list",
                                          jobs=None, override=[]),
                       configure_logging=False)
        with session_scope(sess, global_fallback=True):
            cmd_sources(sess, None)
        capsys.readouterr()
        assert "library" not in sess._resources      # 没建 VFS
        assert "security" not in sess._resources     # 连安全管理器都没建
        assert not (project / "content").exists()


# 组合冲突（list 带名字、info 带 -j 等）由 argparse 层拒绝：
# 见 tests/test_cli_smoke.py 的子进程用例。


# --------------------------------------------------------------------------- #
# update
# --------------------------------------------------------------------------- #

class TestUpdate:
    def test_default_sources_only_and_jobs_fallback(self, project, monkeypatch):
        calls: dict = {}
        _patch_update(monkeypatch, calls)

        config = AppConfig(root=project)
        _run(config, cmd="update")
        assert calls["root_index"] is True
        assert [s["id"] for s in calls["src_dicts"]] == ["builtin:demo-on"]
        assert calls["jobs"] == 2                      # 未显式传 → 回落默认
        assert calls["lock_dir"] == config.data_dir / "lock"
        # 没有插件目录 → 模块注册表里只有内置（插件开关默认打开）
        assert calls["modules"] is not None
        assert calls["modules"].plugins is not None
        assert calls["modules"].plugins.manifests == {}

    def test_src_dict_keys_and_values(self, project, monkeypatch):
        calls: dict = {}
        _patch_update(monkeypatch, calls)

        _run(AppConfig(root=project), names=["demo-off"], cmd="update",
             jobs=4)
        (d,) = calls["src_dicts"]
        assert set(d) == {"id", "_bare_name", "description", "path",
                          "pipeline", "parallel", "_timeout"}
        assert d["id"] == "builtin:demo-off" and d["_bare_name"] == "demo-off"
        assert d["description"] == "非默认源" and d["path"] == "sub"
        assert d["parallel"] is False
        assert calls["jobs"] == 4
        assert calls["index"] == ["builtin:demo-off"]  # 成功后补目录索引

    def test_override_is_applied(self, project, monkeypatch):
        """`--override` 只改 pipeline 的 params（源级字段不再可覆盖）。"""
        calls: dict = {}
        _patch_update(monkeypatch, calls)

        _run(AppConfig(root=project), names=["demo-off"], cmd="update",
             override=[_override_type(
                 "demo-off@builtin:get-repo$strategy=tarball")])
        (d,) = calls["src_dicts"]
        assert d["pipeline"][0]["params"]["strategy"] == "tarball"
        assert d["path"] == "sub"                   # 源级字段保持不变
        assert d["parallel"] is False

    def test_unknown_name_exits_4(self, project, monkeypatch):
        _patch_update(monkeypatch, {})
        assert _code(AppConfig(root=project), names=["nope"],
                     cmd="update") == 4

    def test_all_non_default_is_noop(self, tmp_path, monkeypatch):
        _write_sources(tmp_path, [{"id": "off"}])
        _patch_update(monkeypatch, {})
        _run(AppConfig(root=tmp_path), cmd="update")     # no-op，不退出

    def test_reports_failure_per_source(self, project, monkeypatch, capsys):
        calls: dict = {}
        _patch_update(monkeypatch, calls)
        import src.cli.commands.sources as mod
        monkeypatch.setattr(
            mod, "update_sources",
            lambda src, vfs, **kw: {s["id"]: (0, 0, RuntimeError("网络错误"))
                                    for s in src})

        with pytest.raises(SystemExit) as e:
            _run(AppConfig(root=project), cmd="update")
        assert e.value.code == 1                  # 全部失败 → 通用失败
        err = capsys.readouterr().err
        assert "更新失败" in err and "网络错误" in err


# --------------------------------------------------------------------------- #
# 过滤：tag / out-of-date / force
# --------------------------------------------------------------------------- #

def _write_lock(root: Path, table: dict) -> None:
    p = root / "data" / "lock" / "sources-lock.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(table, ensure_ascii=False), encoding="utf-8")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TestFilters:
    @pytest.fixture
    def tagged(self, tmp_path: Path) -> Path:
        _write_sources(tmp_path, [
            {"id": "a", "tags": ["builtin:default", "builtin:daily"]},
            {"id": "b", "tags": ["builtin:daily"]},
            {"id": "c", "tags": ["builtin:weekly"]},
            {"id": "d"},
        ])
        return tmp_path

    def test_tag_group_is_or(self, tagged, monkeypatch):
        calls: dict = {}
        _patch_update(monkeypatch, calls)
        _run(AppConfig(root=tagged), cmd="update", tag=["daily,weekly"])
        assert [s["id"] for s in calls["src_dicts"]] == [
            "builtin:a", "builtin:b", "builtin:c"]

    def test_multiple_tags_are_and(self, tagged, monkeypatch):
        calls: dict = {}
        _patch_update(monkeypatch, calls)
        _run(AppConfig(root=tagged), cmd="update", tag=["daily", "default"])
        assert [s["id"] for s in calls["src_dicts"]] == ["builtin:a"]

    def test_name_and_tag_intersect(self, tagged, monkeypatch):
        calls: dict = {}
        _patch_update(monkeypatch, calls)
        _run(AppConfig(root=tagged), cmd="update", names=["a", "c"],
             tag=["weekly"])
        assert [s["id"] for s in calls["src_dicts"]] == ["builtin:c"]

    def test_bare_update_uses_default_tag(self, tagged, monkeypatch):
        calls: dict = {}
        _patch_update(monkeypatch, calls)
        _run(AppConfig(root=tagged), cmd="update")
        assert [s["id"] for s in calls["src_dicts"]] == ["builtin:a"]

    def test_out_of_date_skips_fresh(self, tmp_path, monkeypatch):
        _write_sources(tmp_path, [
            {"id": "fresh", "tags": ["builtin:default"],
             "update_policy": {"interval": 3600}}])
        stamp = {"version": 0, "time": _now(), "succeeded": True}
        _write_lock(tmp_path, {"builtin:fresh": {
            "last_success": stamp, "last_attempt": stamp, "failures": 0}})
        calls: dict = {}
        _patch_update(monkeypatch, calls)

        _run(AppConfig(root=tmp_path), cmd="update", out_of_date=True)
        assert "src_dicts" not in calls                 # 未到期 → 不更新

        _run(AppConfig(root=tmp_path), cmd="update", tag=["builtin:default"])
        assert [s["id"] for s in calls["src_dicts"]] == ["builtin:fresh"]

    def test_version_bump_is_due(self, tmp_path, monkeypatch):
        _write_sources(tmp_path, [
            {"id": "bumped", "version": 2, "tags": ["builtin:default"],
             "update_policy": {"interval": 86400}}])
        stamp = {"version": 1, "time": _now(), "succeeded": True}
        _write_lock(tmp_path, {"builtin:bumped": {
            "last_success": stamp, "last_attempt": stamp, "failures": 0}})
        calls: dict = {}
        _patch_update(monkeypatch, calls)
        _run(AppConfig(root=tmp_path), cmd="update", out_of_date=True)
        assert [s["id"] for s in calls["src_dicts"]] == ["builtin:bumped"]

    def test_force_ignores_max_failures(self, tmp_path, monkeypatch):
        _write_sources(tmp_path, [
            {"id": "bad", "tags": ["builtin:default"],
             "update_policy": {"max_failures": 2}}])
        _write_lock(tmp_path, {"builtin:bad": {
            "last_attempt": {"version": 0, "time": _now(),
                             "succeeded": False},
            "failures": 2}})
        calls: dict = {}
        _patch_update(monkeypatch, calls)

        _run(AppConfig(root=tmp_path), cmd="update", tag=["builtin:default"])
        assert "src_dicts" not in calls                 # 连续失败封顶

        _run(AppConfig(root=tmp_path), cmd="update", tag=["builtin:default"],
             force=True)
        assert [s["id"] for s in calls["src_dicts"]] == ["builtin:bad"]

    def test_list_filters_by_tag(self, tagged, capsys):
        _run(AppConfig(root=tagged), cmd="list", tag=["daily"])
        out = capsys.readouterr().out
        assert "  a  builtin:a" in out and "  b  builtin:b" in out
        assert "  c  builtin:c" not in out and "  d  builtin:d" not in out
