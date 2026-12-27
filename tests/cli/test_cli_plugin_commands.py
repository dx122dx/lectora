# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件 CLI 命令：manifest 发现、顶层帮助不导入、选中后激活并执行。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from lectora.cli._main import main
from lectora.components.config import ConfigError
from lectora.components.paths.layout import Paths
from lectora.components.plugin.manifest import parse_manifest
from lectora.components.plugin.root import PluginRoot
from lectora.components.plugin.view import PluginView


def _project(tmp_path: Path, *, trusted: bool = True) -> Path:
    root = tmp_path / "proj"
    for name in ("data", "content", "assets", "tasks", "overrides", "plugins"):
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def _write_command_plugin(root: Path, pid: str, name: str = "hello",
                          marker: Path | None = None,
                          import_marker: Path | None = None) -> Path:
    folder = root / "plugins" / pid
    pkg = folder / "cmds"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    marker_repr = repr(str(marker)) if marker is not None else None
    import_marker_repr = (repr(str(import_marker))
                          if import_marker is not None else None)
    source = (
        "import argparse\n"
        "from pathlib import Path\n"
        "from lectora.components.cli.node import CommandNodeBase\n"
        + (f"Path({import_marker_repr}).write_text('imported', encoding='utf-8')\n"
           if import_marker_repr else "")
        + "class Hello(CommandNodeBase):\n"
        "    permissions = ('*://**',)\n"
        "    def add_arguments(self, parser, config=None):\n"
        "        parser.add_argument('who', nargs='?', default='世界')\n"
        "        parser.add_argument('--suffix', default='!')\n"
        "    def run(self, args):\n"
        + (f"        Path({marker_repr}).write_text(args.who + args.suffix, "
           "encoding='utf-8')\n" if marker_repr else "        pass\n")
    )
    (pkg / "hello.py").write_text(source, encoding="utf-8")
    (folder / "plugin.json").write_text(json.dumps({
        "id": pid, "version": "1.0.0", "api_version": 2,
        "provides": {"lectora:cli.command": {
            name: {"ref": "cmds.hello:Hello", "help": "打个招呼",
                   "description": "向指定对象问好"},
        }},
    }, ensure_ascii=False), encoding="utf-8")
    return folder


def _main_argv(root: Path, *argv: str, trusted: bool = True) -> list[str]:
    return [f"-Droot={root}", f"-cplugin.trusted={'true' if trusted else 'false'}",
            *argv]


def test_root_help_lists_plugin_command_without_import(tmp_path, capsys):
    root = _project(tmp_path)
    imported = tmp_path / "imported.txt"
    _write_command_plugin(root, "greeter", import_marker=imported)
    with pytest.raises(SystemExit) as e:
        main(_main_argv(root, "--help"))
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "hello" in out
    assert "打个招呼" in out
    assert not imported.exists()


def test_plugin_command_executes_after_activation(tmp_path, capsys):
    root = _project(tmp_path)
    result = tmp_path / "result.txt"
    imported = tmp_path / "imported.txt"
    _write_command_plugin(root, "greeter", marker=result,
                          import_marker=imported)
    main(_main_argv(root, "hello", "临高", "--suffix", "？"))
    assert imported.exists()
    assert result.read_text(encoding="utf-8") == "临高？"


def test_plugin_command_help_shows_real_options(tmp_path, capsys):
    root = _project(tmp_path)
    _write_command_plugin(root, "greeter")
    with pytest.raises(SystemExit) as e:
        main(_main_argv(root, "hello", "--help"))
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "--suffix" in out


def test_help_subcommand_activates_plugin_command(tmp_path, capsys):
    root = _project(tmp_path)
    _write_command_plugin(root, "greeter")
    main(_main_argv(root, "help", "hello"))
    out = capsys.readouterr().out
    assert "--suffix" in out


def test_untrusted_plugin_command_not_executed(tmp_path, capsys):
    root = _project(tmp_path)
    result = tmp_path / "result.txt"
    _write_command_plugin(root, "greeter", marker=result)
    with pytest.raises(SystemExit) as e:
        main(_main_argv(root, "hello", trusted=False))
    assert e.value.code == 1
    assert not result.exists()


def test_manifest_command_requires_help(tmp_path):
    from lectora.components.plugin.loader import load_plugins

    root = _project(tmp_path)
    folder = root / "plugins" / "plug"
    folder.mkdir(parents=True)
    (folder / "plugin.json").write_text(json.dumps({
        "id": "plug", "version": "1.0.0", "api_version": 2,
        "provides": {"lectora:cli.command": {"hello": "cmds:Hello"}},
    }), encoding="utf-8")
    reg = load_plugins(_view(root, assume_trusted=True))
    assert "缺少 help" in reg.status["plug"]


def test_discover_rejects_core_and_duplicate_commands(tmp_path):
    root = _project(tmp_path)
    _write_command_plugin(root, "one", name="list")
    _write_command_plugin(root, "two", name="dup")
    _write_command_plugin(root, "three", name="dup")
    paths = Paths(project_root=root, data_dir=root / "data",
                  content_dir=root / "content", assets_dir=root / "assets",
                  tasks_dir=root / "tasks", overrides_dir=root / "overrides",
                  plugin_code_dir=root / "plugins")
    view = PluginView(paths, builtin_dir=root / "no-builtin")
    from lectora.components.cli.plugin_commands import discover_plugin_commands

    specs, issues = discover_plugin_commands(view, {"list"})
    assert specs == []
    assert any("list" in issue for issue in issues)
    assert any("dup" in issue for issue in issues)


def _view(root: Path, *, assume_trusted: bool = False) -> PluginView:
    paths = Paths(project_root=root, data_dir=root / "data",
                  content_dir=root / "content", assets_dir=root / "assets",
                  tasks_dir=root / "tasks", overrides_dir=root / "overrides",
                  plugin_code_dir=root / "plugins")
    return PluginView(paths, assume_trusted=assume_trusted,
                      builtin_dir=root / "no-builtin")


def test_untrusted_plugin_does_not_hide_trusted_command(tmp_path):
    from lectora.components.cli.plugin_commands import discover_plugin_commands

    root = _project(tmp_path)
    _write_command_plugin(root, "good", name="hello")
    _write_command_plugin(root, "bad", name="hello")
    view = _view(root)
    good = next(i for i in view.infos() if i.id == "good")
    view.mark_trusted(good)
    specs, issues = discover_plugin_commands(view, set())
    assert [s.plugin_id for s in specs] == ["good"]
    assert not issues


def test_unavailable_dependency_does_not_hide_healthy_command(tmp_path):
    from lectora.components.cli.plugin_commands import discover_plugin_commands

    root = _project(tmp_path)
    _write_command_plugin(root, "good", name="hello")
    bad_folder = _write_command_plugin(root, "bad", name="hello")
    manifest = json.loads((bad_folder / "plugin.json").read_text(encoding="utf-8"))
    manifest["requires"] = {"ghost": "*"}
    (bad_folder / "plugin.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    view = _view(root, assume_trusted=True)
    specs, issues = discover_plugin_commands(view, set())
    assert [s.plugin_id for s in specs] == ["good"]
    assert not issues


def test_plugin_command_cannot_hijack_help_topic(tmp_path, capsys):
    root = _project(tmp_path)
    _write_command_plugin(root, "cfg", name="config")
    main(_main_argv(root, "help", "config"))
    out = capsys.readouterr().out
    assert "--suffix" not in out
    assert "配置覆盖" in out
