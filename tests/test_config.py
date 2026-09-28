# -*- coding: utf-8 -*-
"""AppConfig：嵌套 FIELDS、优先级、引导字段。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.core.config import (ALL_FIELDS, ASKING_CODE_MAX_LEN, FIELD_BY_NAME,
                             FIELD_BY_PATH, AppConfig, split_key)

# --------------------------------------------------------------------------- #
# 目录树 fixture
# --------------------------------------------------------------------------- #

@pytest.fixture
def project(tmp_path: Path) -> Path:
    """最小项目根：含 data / content / assets / plugins 目录。"""
    (tmp_path / "data").mkdir()
    (tmp_path / "content").mkdir()
    (tmp_path / "assets").mkdir()
    (tmp_path / "plugins").mkdir()
    return tmp_path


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
        assert f.name == "plugin_trusted"

    def test_field_by_name(self):
        f = FIELD_BY_NAME.get("plugin_trusted")
        assert f is not None
        assert f.type == "bool"

    def test_kebab_top_level(self):
        f = FIELD_BY_PATH.get(("export-config",))
        assert f is not None
        assert f.name == "export_config_files"

    def test_nested_kebab(self):
        f = FIELD_BY_PATH.get(("export", "warm-images"))
        assert f is not None
        assert f.name == "export_warm_images"

    def test_all_paths_unique(self):
        paths = [p for p, _ in ALL_FIELDS]
        assert len(paths) == len(set(paths))


# --------------------------------------------------------------------------- #
# ConfigRaw 顶层契约
# --------------------------------------------------------------------------- #

class TestConfigRawSection:
    def test_known_keys_align_with_fields_sections(self):
        """顶层段名须与 FIELDS 对齐（曾把 server 写成 serve）。"""
        from src.core.config import ConfigRaw
        known = set(ConfigRaw.__annotations__)
        assert {"plugins", "plugin", "log", "wiki", "server",
                "export", "type"} <= known

    def test_documented_shape_has_no_mismatch(self):
        """docs/config.md 的形态（plugins 是路径字符串）不得报类型不符。"""
        from src.core.config import ConfigRaw
        from src.typecheck import meta_errors
        cfg = {"plugins": "plugins",
               "plugin": {"enabled": True},
               "server": {"port": 8000}}
        assert meta_errors(cfg, ConfigRaw) == []


# --------------------------------------------------------------------------- #
# 引导字段 root / data
# --------------------------------------------------------------------------- #

class TestBootstrap:

    def test_default_root(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.project_root == project.resolve()
        assert cfg.data_dir == (project / "data").resolve()

    def test_root_via_c(self, project: Path):
        cfg = AppConfig(overrides={"root": str(project)})
        assert cfg.project_root == project.resolve()

    def test_data_via_c(self, project: Path):
        other = project / "mydata"
        other.mkdir()
        cfg = AppConfig(root=project, overrides={"data": str(other)})
        assert cfg.data_dir == other.resolve()

    def test_data_relative(self, project: Path):
        cfg = AppConfig(root=project, overrides={"data": "x"})
        assert cfg.data_dir == (project / "x").resolve()

    def test_lock_dir(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.lock_dir == (project / "data" / "lock").resolve()


# --------------------------------------------------------------------------- #
# 优先级
# --------------------------------------------------------------------------- #

class TestPriority:

    def test_data_config_loaded(self, project: Path):
        (project / "data" / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg = AppConfig(root=project)
        assert cfg.log_level == "DEBUG"

    def test_config_file_replaces_data_config(self, project: Path):
        (project / "data" / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg_file = project / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "WARNING"}}', encoding="utf-8")

        cfg = AppConfig(root=project, config_file=cfg_file)
        assert cfg.log_level == "WARNING"

    def test_config_file_ignores_data_config_extra_keys(
            self, project: Path):
        # data/config.json 里的额外 key 应被忽略
        (project / "data" / "config.json").write_text(
            '{"extra": "should-be-ignored", "log": {"level": "DEBUG"}}',
            encoding="utf-8")
        cfg_file = project / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "WARNING"}}', encoding="utf-8")

        cfg = AppConfig(root=project, config_file=cfg_file)
        assert cfg.log_level == "WARNING"

    def test_cli_overrides_data_config(self, project: Path):
        (project / "data" / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg = AppConfig(
            root=project,
            overrides={"log.level": "WARNING"},
        )
        assert cfg.log_level == "WARNING"

    def test_cli_overrides_config_file(self, project: Path):
        cfg_file = project / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg = AppConfig(
            root=project,
            config_file=cfg_file,
            overrides={"log.level": "ERROR"},
        )
        assert cfg.log_level == "ERROR"

    def test_cli_overrides_default(self, project: Path):
        cfg = AppConfig(
            root=project,
            overrides={"plugin.trusted": "true"},
        )
        assert cfg.plugin_trusted is True


# --------------------------------------------------------------------------- #
# 字段解析
# --------------------------------------------------------------------------- #

class TestFields:

    def test_bool_plugin_enabled(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.plugin_enabled is True
        assert cfg.plugin_trusted is False

    def test_bool_via_c(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"plugin.enabled": "false"})
        assert cfg.plugin_enabled is False

    def test_bool_forms(self, project: Path):
        for v in ("1", "true", "yes", "on", "TRUE", "Yes"):
            cfg = AppConfig(root=project,
                            overrides={"plugin.trusted": v})
            assert cfg.plugin_trusted is True, v
        for v in ("0", "false", "no", "off", "FALSE", "No"):
            cfg = AppConfig(root=project,
                            overrides={"plugin.trusted": v})
            assert cfg.plugin_trusted is False, v

    def test_int_server_port(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"server.port": "9000"})
        assert cfg.server_port == 9000

    def test_path_content(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.content_dir == (project / "content").resolve()

    def test_path_override_absolute(self, project: Path, tmp_path: Path):
        other = tmp_path / "other_content"
        cfg = AppConfig(root=project,
                        overrides={"content": str(other)})
        assert cfg.content_dir == other.resolve()

    def test_path_list_default(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.sources_files == [(project / "data" / "sources.json").resolve()]

    def test_path_list_override(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"sources": "a.json"})
        assert cfg.export_config_files is not None
        assert cfg.sources_files == [(project / "a.json").resolve()]

    def test_kebab_export_config(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"export-config": "a.json"})
        assert cfg.export_config_files == [(project / "a.json").resolve()]

    def test_nested_kebab_export_warm(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"export.warm-images": "false"})
        assert cfg.export_warm_images is False

    def test_str_wiki_base(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"wiki.base": "https://x.example"})
        assert cfg.wiki_base == "https://x.example"

    def test_path_optional_log_file(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.log_file is None
        cfg = AppConfig(root=project,
                        overrides={"log.file": "x.log"})
        assert cfg.log_file == (project / "x.log").resolve()


# --------------------------------------------------------------------------- #
# server.auth.asking-code（人工核对码）
# --------------------------------------------------------------------------- #

class TestAskingCode:

    def test_defaults(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.server_auth_asking_code_length == 6
        assert cfg.server_auth_asking_code_shown_in_console is True

    def test_length_override(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.length": "8"})
        assert cfg.server_auth_asking_code_length == 8

    def test_length_zero_disables(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.length": "0"})
        assert cfg.server_auth_asking_code_length == 0

    def test_negative_length_rejected(self, project: Path):
        with pytest.raises(ValueError) as ei:
            AppConfig(root=project, overrides={
                "server.auth.asking-code.length": "-1"})
        assert "asking-code.length 不能为负" in str(ei.value)

    def test_max_length_ok(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.length": str(ASKING_CODE_MAX_LEN)})
        assert cfg.server_auth_asking_code_length == ASKING_CODE_MAX_LEN

    def test_too_large_length_rejected(self, project: Path):
        """离谱位数（如 1145141919810）直接拒：前端会按位数分配内存。"""
        with pytest.raises(ValueError) as ei:
            AppConfig(root=project, overrides={
                "server.auth.asking-code.length": "1145141919810"})
        assert "asking-code.length 过大" in str(ei.value)
        with pytest.raises(ValueError):
            AppConfig(root=project, overrides={
                "server.auth.asking-code.length": str(ASKING_CODE_MAX_LEN + 1)})

    def test_shown_in_console(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.shown-in-console": "false"})
        assert cfg.server_auth_asking_code_shown_in_console is False

    def test_from_config_file(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"server": {"auth": {"asking-code": {
                "length": 4, "shown-in-console": False}}}}),
            encoding="utf-8")
        cfg = AppConfig(root=project)
        assert cfg.server_auth_asking_code_length == 4
        assert cfg.server_auth_asking_code_shown_in_console is False


# --------------------------------------------------------------------------- #
# 未知 key
# --------------------------------------------------------------------------- #

class TestUnknownKey:

    def test_unknown_top(self, project: Path):
        with pytest.raises(ValueError) as ei:
            AppConfig(root=project, overrides={"nope": "x"})
        assert "未知的 -c 键" in str(ei.value)

    def test_unknown_nested(self, project: Path):
        with pytest.raises(ValueError):
            AppConfig(root=project,
                      overrides={"plugin.no-such": "x"})

    def test_empty_key(self, project: Path):
        with pytest.raises(ValueError):
            AppConfig(root=project, overrides={"": "x"})


# --------------------------------------------------------------------------- #
# from_args
# --------------------------------------------------------------------------- #

class TestFromArgs:

    def test_basic(self, project: Path):
        class Args:
            config_overrides = {"plugin.trusted": "true"}
            config_file = None

        cfg = AppConfig.from_args(Args(), project)
        assert cfg.plugin_trusted is True
        assert cfg.project_root == project.resolve()

    def test_with_config_file(self, project: Path):
        cfg_file = project / "custom.json"
        cfg_file.write_text('{"log": {"level": "ERROR"}}',
                            encoding="utf-8")

        class Args:
            config_overrides = {}
            config_file = cfg_file

        cfg = AppConfig.from_args(Args(), project)
        assert cfg.log_level == "ERROR"

    def test_getattr_fallback(self, project: Path):
        # args 无 config_file 属性时不能崩
        class Args:
            config_overrides = {}

        cfg = AppConfig.from_args(Args(), project)
        assert cfg.log_level == "INFO"


# --------------------------------------------------------------------------- #
# lock_dir / data 目录
# --------------------------------------------------------------------------- #

class TestAuxiliary:

    def test_lock_dir_is_under_data(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.lock_dir.parent == cfg.data_dir

    def test_lock_dir_respects_data_override(self, project: Path):
        other = project / "elsewhere"
        other.mkdir()
        cfg = AppConfig(root=project,
                        overrides={"data": str(other)})
        assert cfg.lock_dir == other.resolve() / "lock"

    def test_config_file_attr(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.config_file is None

        f = project / "x.json"
        f.write_text("{}", encoding="utf-8")
        cfg = AppConfig(root=project, config_file=f)
        assert cfg.config_file == f.resolve()


class TestSourceBoolParsing:
    """sources.json 的布尔键：带引号的 `"false"` 不能反向变 True。"""

    def test_quoted_false_is_false(self):
        from src.core.config import source_from_item
        info = source_from_item({"name": "s", "parallel": "false",
                                 "default": "false"})
        assert info.parallel is False
        assert info.default is False

    def test_real_bool_untouched(self):
        from src.core.config import source_from_item
        info = source_from_item({"name": "s", "parallel": True,
                                 "default": True})
        assert info.parallel is True
        assert info.default is True

    def test_string_truthy_forms(self):
        from src.core.config import source_from_item
        assert source_from_item({"name": "s", "parallel": "yes"}).parallel \
            is True
        assert source_from_item({"name": "s", "parallel": "0"}).parallel \
            is False