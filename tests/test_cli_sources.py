# -*- coding: utf-8 -*-
"""``sources`` 子命令：查看（默认）/ 列表 / 更新（直调 cmd_sources，不跑子进程）。

关注点：只读动作不触网也不写盘、参数组合冲突 fail-fast（退出码 2）、
``--update`` 与旧 ``update`` 等价（目标源 / 并行度 / override 一致）。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.cli._overrides import _override_type
from src.cli.commands.sources import cmd_sources
from src.core.config import AppConfig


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
    """两个源：一个默认、一个非默认（带描述 / path / 并行 / pipeline）。"""
    _write_sources(tmp_path, [
        {"name": "demo-on", "description": "默认源"},
        {"name": "demo-off", "description": "非默认源", "default": False,
         "path": "sub", "parallel": False, "pipeline": ["builtin:get-repo"]},
    ])
    return tmp_path


def _boom(*_a, **_kw):
    raise AssertionError("只读动作不该触网 / 不该写盘")


def _run(config: AppConfig, *, source=(), action="auto", jobs=None, override=()):
    args = argparse.Namespace(source=list(source), action=action,
                              jobs=jobs, override=list(override))
    cmd_sources(args, config)


def _code(config: AppConfig, **kw) -> int:
    """跑一次并取退出码（失败路径用退出码表达结果）。"""
    with pytest.raises(SystemExit) as e:
        _run(config, **kw)
    return int(e.value.code or 0)


def _patch_update(monkeypatch, calls: dict) -> None:
    """把更新路径上的重活全部换掉：不触网、不写盘、不建环境。"""
    import src.cli.commands.sources as mod

    def fake_update(src_dicts, vfs, *, jobs, hub, lock_dir, registry):
        calls["src_dicts"] = src_dicts
        calls["jobs"] = jobs
        calls["lock_dir"] = lock_dir
        calls["registry"] = registry
        return {s["name"]: (1, 2, None) for s in src_dicts}

    monkeypatch.setattr(mod, "update_sources", fake_update)
    monkeypatch.setattr(mod, "ensure_root_index",
                        lambda vfs: calls.setdefault("root_index", True))
    monkeypatch.setattr(mod, "install_app_context",
                        lambda ctx: calls.setdefault("ctx", ctx))
    monkeypatch.setattr(mod, "write_index_if_missing",
                        lambda s, vfs: calls.setdefault("index", []).append(s["name"]))
    monkeypatch.setattr(mod, "load_lib",
                        lambda cfg: SimpleNamespace(collect=lambda sel: [1, 2, 3]))
    monkeypatch.setattr(mod, "Library", lambda cfg: None)
    monkeypatch.setattr(mod, "AppContext",
                        SimpleNamespace(from_config=lambda cfg, lib: "CTX"))


# --------------------------------------------------------------------------- #
# 默认动作 = 信息查看（只读）
# --------------------------------------------------------------------------- #

class TestInfo:
    def test_bare_run_is_readonly(self, project, monkeypatch, capsys):
        """裸跑只读配置：连更新 / 建根索引的入口都不许被碰到。"""
        import src.cli.commands.sources as mod
        monkeypatch.setattr(mod, "update_sources", _boom)
        monkeypatch.setattr(mod, "ensure_root_index", _boom)

        _run(AppConfig(root=project))
        out = capsys.readouterr().out
        assert "▸ builtin:demo-on" in out and "▸ builtin:demo-off" in out
        assert not (project / "content").exists()      # 没有顺手建目录

    def test_info_filters_by_name(self, project, capsys):
        _run(AppConfig(root=project), source=["demo-off"])
        out = capsys.readouterr().out
        assert "▸ builtin:demo-off" in out
        assert "demo-on" not in out

    def test_info_accepts_qualified_name(self, project, capsys):
        _run(AppConfig(root=project), source=["builtin:demo-on"])
        assert "▸ builtin:demo-on" in capsys.readouterr().out

    def test_info_shows_pipeline_and_parallel(self, project, capsys):
        _run(AppConfig(root=project), source=["demo-off"])
        out = capsys.readouterr().out
        assert "pipeline" in out and "get-repo" in out
        assert "并行    : 否" in out               # 显式 false

    def test_info_parallel_unset_is_auto(self, project, capsys):
        """未写 parallel = 交给 pipeline 判定，不能显示成「否」。"""
        _run(AppConfig(root=project), source=["demo-on"])
        assert "并行    : 自动" in capsys.readouterr().out

    def test_unknown_name_exits_1(self, project, capsys):
        assert _code(AppConfig(root=project), source=["nope"]) == 1
        err = capsys.readouterr().err
        assert "未找到数据源: nope" in err
        assert err.count("未找到") == 1        # 原因与前缀重复，不再多印一遍

    def test_ambiguous_bare_name_shows_reason(self, tmp_path, capsys):
        """裸名撞多个命名空间：真正有信息量的原因要照常给出。"""
        _write_sources(tmp_path, [{"name": "ns1:dup"}, {"name": "ns2:dup"}])
        assert _code(AppConfig(root=tmp_path), source=["dup"]) == 1
        err = capsys.readouterr().err
        assert "未找到数据源: dup" in err
        assert "多个命名空间" in err

    def test_no_sources_configured(self, tmp_path):
        (tmp_path / "data").mkdir()
        assert _code(AppConfig(root=tmp_path)) == 1


# --------------------------------------------------------------------------- #
# --list
# --------------------------------------------------------------------------- #

class TestList:
    def test_lists_all_with_marks(self, project, capsys):
        _run(AppConfig(root=project), action="list")
        out = capsys.readouterr().out
        assert "已配置数据源（2 个）" in out
        assert "builtin:demo-on" in out and "builtin:demo-off" in out
        assert "默认" in out and "非默认" in out
        assert "path: ." in out and "path: sub" in out


# --------------------------------------------------------------------------- #
# 参数组合冲突：一律退出 2（fail-fast）
# --------------------------------------------------------------------------- #

class TestUsageConflicts:
    def test_list_rejects_names(self, project):
        assert _code(AppConfig(root=project), source=["demo-on"],
                     action="list") == 2

    @pytest.mark.parametrize("action", ["list", "info"])
    def test_readonly_rejects_explicit_jobs(self, project, action):
        """显式 ``-j 2`` 也算用法错误：只有 --update 吃并行度。"""
        assert _code(AppConfig(root=project), action=action, jobs=2) == 2

    @pytest.mark.parametrize("action", ["list", "info"])
    def test_readonly_rejects_override(self, project, action):
        spec = _override_type("demo-on$retry.max_times=3")
        assert _code(AppConfig(root=project), action=action,
                     override=[spec]) == 2

    def test_bare_run_rejects_override(self, project):
        """默认动作也是 info：裸跑带 --override 同样是用法错误。"""
        spec = _override_type("demo-on$retry.max_times=3")
        assert _code(AppConfig(root=project), override=[spec]) == 2


# --------------------------------------------------------------------------- #
# --update（与旧 update 等价）
# --------------------------------------------------------------------------- #

class TestUpdate:
    def test_default_sources_only_and_jobs_fallback(self, project, monkeypatch):
        calls: dict = {}
        _patch_update(monkeypatch, calls)

        config = AppConfig(root=project)
        _run(config, action="update")
        assert calls["root_index"] is True
        assert [s["name"] for s in calls["src_dicts"]] == ["builtin:demo-on"]
        assert calls["jobs"] == 2                      # 未显式传 → 回落默认
        assert calls["lock_dir"] == config.lock_dir
        assert calls["registry"] is None

    def test_src_dict_keys_and_values(self, project, monkeypatch):
        calls: dict = {}
        _patch_update(monkeypatch, calls)

        _run(AppConfig(root=project), source=["demo-off"], action="update",
             jobs=4)
        (d,) = calls["src_dicts"]
        assert set(d) == {"name", "_bare_name", "description", "path",
                          "pipeline", "parallel"}
        assert d["name"] == "builtin:demo-off" and d["_bare_name"] == "demo-off"
        assert d["description"] == "非默认源" and d["path"] == "sub"
        assert d["parallel"] is False
        assert calls["jobs"] == 4
        assert calls["index"] == ["builtin:demo-off"]  # 成功后补目录索引

    def test_override_is_applied(self, project, monkeypatch):
        """`--override` 只改 pipeline 的 params（源级字段不再可覆盖）。"""
        calls: dict = {}
        _patch_update(monkeypatch, calls)

        _run(AppConfig(root=project), source=["demo-off"], action="update",
             override=[_override_type(
                 "demo-off@builtin:get-repo$strategy=tarball")])
        (d,) = calls["src_dicts"]
        assert d["pipeline"][0]["params"]["strategy"] == "tarball"
        assert d["path"] == "sub"                   # 源级字段保持不变
        assert d["parallel"] is False

    def test_unknown_name_exits_1(self, project, monkeypatch):
        _patch_update(monkeypatch, {})
        assert _code(AppConfig(root=project), source=["nope"],
                     action="update") == 1

    def test_all_non_default_exits_1(self, tmp_path, monkeypatch):
        _write_sources(tmp_path, [{"name": "off", "default": False}])
        _patch_update(monkeypatch, {})
        assert _code(AppConfig(root=tmp_path), action="update") == 1

    def test_reports_failure_per_source(self, project, monkeypatch, capsys):
        calls: dict = {}
        _patch_update(monkeypatch, calls)
        import src.cli.commands.sources as mod
        monkeypatch.setattr(
            mod, "update_sources",
            lambda src, vfs, **kw: {s["name"]: (0, 0, RuntimeError("网络错误"))
                                    for s in src})

        _run(AppConfig(root=project), action="update")
        err = capsys.readouterr().err
        assert "更新失败" in err and "网络错误" in err
