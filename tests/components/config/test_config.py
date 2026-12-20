# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""AppConfig 核心：键解析 / 字段表 / 优先级 / 引导字段。"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from tests.support import make_boot, make_config, make_session
from lectora.components.cli.overrides import _override_type, cli_rules
from lectora.components.config import ALL_FIELDS, ASKING_CODE_MAX_LEN, FIELD_BY_PATH, AppConfig, split_key
from lectora.components.catalog import FormatConfigError, FormatItem, SourceConfigError, find_format, load_formats, normalize_formats, source_from_item
from lectora.components.pipeline.overrides import apply_format_rules

from tests.components.config._config_support import (  # noqa: F401
    _collect, _problems, project,
)




# --------------------------------------------------------------------------- #
# split_key
# --------------------------------------------------------------------------- #

class TestSplitKey:
    def test_dotted(self):
        assert split_key("plugin.trusted") == ("plugin", "trusted")

    def test_kebab(self):
        assert split_key("export-config") == ("export-config",)

    def test_nested_with_kebab(self):
        assert split_key("export.warm-images") == ("export", "warm-images")

    def test_empty(self):
        assert split_key("") == ()
        assert split_key("..") == ()
        assert split_key(".a.") == ("a",)


# --------------------------------------------------------------------------- #
# ALL_FIELDS / 索引
# --------------------------------------------------------------------------- #

class TestFieldIndex:
    def test_all_fields_not_empty(self):
        assert len(ALL_FIELDS) > 10

    def test_field_by_path(self):
        f = FIELD_BY_PATH.get(("plugin", "trusted"))
        assert f is not None
        assert f.type.label == "bool"

    def test_kebab_top_level(self):
        f = FIELD_BY_PATH.get(("export-config",))
        assert f is not None
        assert f.type.label == "path_list"

    def test_nested_kebab(self):
        f = FIELD_BY_PATH.get(("export", "warm-images"))
        assert f is not None
        assert f.type.label == "bool"

    def test_all_paths_unique(self):
        paths = [p for p, _ in ALL_FIELDS]
        assert len(paths) == len(set(paths))


# --------------------------------------------------------------------------- #
# 引导字段 root / data
# --------------------------------------------------------------------------- #

class TestBootstrap:

    def test_default_root(self, project: Path):
        boot = make_boot(project)
        assert boot.snapshot.root == project.resolve()
        assert boot.snapshot.data == (project / "data").resolve()

    def test_root_via_d(self, project: Path):
        boot = make_boot(Path.cwd(), {"root": str(project)})
        assert boot.snapshot.root == project.resolve()

    def test_data_via_d(self, project: Path):
        other = project / "mydata"
        other.mkdir()
        boot = make_boot(project, {"data": str(other)})
        assert boot.snapshot.data == other.resolve()

    def test_data_relative(self, project: Path):
        boot = make_boot(project, {"data": "x"})
        assert boot.snapshot.data == (project / "x").resolve()


# --------------------------------------------------------------------------- #
# 优先级
# --------------------------------------------------------------------------- #

class TestPriority:

    def test_data_config_loaded(self, project: Path):
        (project / "data" / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg = make_config(root=project)
        assert cfg.snapshot.log.level == "DEBUG"

    def test_config_file_replaces_data_config(self, project: Path):
        (project / "data" / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg_file = project / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "WARNING"}}', encoding="utf-8")

        cfg = make_config(root=project, config_file=cfg_file)
        assert cfg.snapshot.log.level == "WARNING"

    def test_config_file_ignores_data_config_extra_keys(
            self, project: Path):
        # data/config.json 里的额外 key 应被忽略
        (project / "data" / "config.json").write_text(
            '{"extra": "should-be-ignored", "log": {"level": "DEBUG"}}',
            encoding="utf-8")
        cfg_file = project / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "WARNING"}}', encoding="utf-8")

        cfg = make_config(root=project, config_file=cfg_file)
        assert cfg.snapshot.log.level == "WARNING"

    def test_cli_overrides_data_config(self, project: Path):
        (project / "data" / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg = make_config(
            root=project,
            overrides={"log.level": "WARNING"},
        )
        assert cfg.snapshot.log.level == "WARNING"

    def test_cli_overrides_config_file(self, project: Path):
        cfg_file = project / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg = make_config(
            root=project,
            config_file=cfg_file,
            overrides={"log.level": "ERROR"},
        )
        assert cfg.snapshot.log.level == "ERROR"

    def test_cli_overrides_default(self, project: Path):
        cfg = make_config(
            root=project,
            overrides={"plugin.trusted": "true"},
        )
        assert cfg.snapshot.plugin.trusted is True


# --------------------------------------------------------------------------- #
# 字段解析
# --------------------------------------------------------------------------- #

class TestFields:

    def test_bool_plugin_enabled(self, project: Path):
        cfg = make_config(root=project)
        assert cfg.snapshot.plugin.enabled is True
        assert cfg.snapshot.plugin.trusted is False

    def test_bool_via_c(self, project: Path):
        cfg = make_config(root=project,
                        overrides={"plugin.enabled": "false"})
        assert cfg.snapshot.plugin.enabled is False

    def test_bool_forms(self, project: Path):
        for v in ("1", "true", "yes", "on", "TRUE", "Yes"):
            cfg = make_config(root=project,
                            overrides={"plugin.trusted": v})
            assert cfg.snapshot.plugin.trusted is True, v
        for v in ("0", "false", "no", "off", "FALSE", "No"):
            cfg = make_config(root=project,
                            overrides={"plugin.trusted": v})
            assert cfg.snapshot.plugin.trusted is False, v

    def test_int_server_port(self, project: Path):
        cfg = make_config(root=project,
                        overrides={"server.port": "9000"})
        assert cfg.snapshot.server.port == 9000

    def test_path_content(self, project: Path):
        cfg = make_config(root=project)
        assert cfg.snapshot.content == (project / "content").resolve()

    def test_path_override_absolute(self, project: Path, tmp_path: Path):
        other = tmp_path / "other_content"
        cfg = make_config(root=project,
                        overrides={"content": str(other)})
        assert cfg.snapshot.content == other.resolve()

    def test_path_list_default(self, project: Path):
        cfg = make_config(root=project)
        assert cfg.snapshot.sources == [(project / "data" / "sources.json").resolve()]

    def test_path_list_override(self, project: Path):
        cfg = make_config(root=project,
                        overrides={"sources": "a.json"})
        assert cfg.snapshot.export_config is not None
        assert cfg.snapshot.sources == [(project / "a.json").resolve()]

    def test_kebab_export_config(self, project: Path):
        cfg = make_config(root=project,
                        overrides={"export-config": "a.json"})
        assert cfg.snapshot.export_config == [(project / "a.json").resolve()]

    def test_nested_kebab_export_warm(self, project: Path):
        cfg = make_config(root=project,
                        overrides={"export.warm-images": "false"})
        assert cfg.snapshot.export.warm_images is False

    def test_path_optional_log_file(self, project: Path):
        cfg = make_config(root=project)
        assert cfg.snapshot.log.file is None
        cfg = make_config(root=project,
                        overrides={"log.file": "x.log"})
        assert cfg.snapshot.log.file == (project / "x.log").resolve()
