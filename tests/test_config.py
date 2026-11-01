# -*- coding: utf-8 -*-
"""AppConfig：嵌套 FIELDS、优先级、引导字段。"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from src.cli._overrides import _override_type, cli_rules
from src.core.config import (ALL_FIELDS, ASKING_CODE_MAX_LEN, FIELD_BY_PATH,
                             AppConfig, FormatConfigError, FormatItem,
                             SourceConfigError, find_format, load_formats,
                             normalize_formats, source_from_item, split_key)
from src.pipeline.overrides import apply_format_rules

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


def _problems(cfg) -> str:
    """配置诊断的文本（宽松模式渲染）。"""
    return "\n".join(p.text() for p in cfg.problems)


def _collect(records: list[logging.LogRecord]) -> logging.Handler:
    """收集 logger 记录。

    不靠 caplog：``setup_logging`` 会关掉 reader logger 的 propagate，caplog
    （挂在 root 上）就看不见了——断言会随测试顺序时灵时不灵。
    """

    class _Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    return _Handler()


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


# --------------------------------------------------------------------------- #
# 优先级
# --------------------------------------------------------------------------- #

class TestPriority:

    def test_data_config_loaded(self, project: Path):
        (project / "data" / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg = AppConfig(root=project)
        assert cfg.snapshot.log.level == "DEBUG"

    def test_config_file_replaces_data_config(self, project: Path):
        (project / "data" / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg_file = project / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "WARNING"}}', encoding="utf-8")

        cfg = AppConfig(root=project, config_file=cfg_file)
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

        cfg = AppConfig(root=project, config_file=cfg_file)
        assert cfg.snapshot.log.level == "WARNING"

    def test_cli_overrides_data_config(self, project: Path):
        (project / "data" / "config.json").write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg = AppConfig(
            root=project,
            overrides={"log.level": "WARNING"},
        )
        assert cfg.snapshot.log.level == "WARNING"

    def test_cli_overrides_config_file(self, project: Path):
        cfg_file = project / "custom.json"
        cfg_file.write_text(
            '{"log": {"level": "DEBUG"}}', encoding="utf-8")
        cfg = AppConfig(
            root=project,
            config_file=cfg_file,
            overrides={"log.level": "ERROR"},
        )
        assert cfg.snapshot.log.level == "ERROR"

    def test_cli_overrides_default(self, project: Path):
        cfg = AppConfig(
            root=project,
            overrides={"plugin.trusted": "true"},
        )
        assert cfg.snapshot.plugin.trusted is True


# --------------------------------------------------------------------------- #
# 字段解析
# --------------------------------------------------------------------------- #

class TestFields:

    def test_bool_plugin_enabled(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.snapshot.plugin.enabled is True
        assert cfg.snapshot.plugin.trusted is False

    def test_bool_via_c(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"plugin.enabled": "false"})
        assert cfg.snapshot.plugin.enabled is False

    def test_bool_forms(self, project: Path):
        for v in ("1", "true", "yes", "on", "TRUE", "Yes"):
            cfg = AppConfig(root=project,
                            overrides={"plugin.trusted": v})
            assert cfg.snapshot.plugin.trusted is True, v
        for v in ("0", "false", "no", "off", "FALSE", "No"):
            cfg = AppConfig(root=project,
                            overrides={"plugin.trusted": v})
            assert cfg.snapshot.plugin.trusted is False, v

    def test_int_server_port(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"server.port": "9000"})
        assert cfg.snapshot.server.port == 9000

    def test_path_content(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.snapshot.content == (project / "content").resolve()

    def test_path_override_absolute(self, project: Path, tmp_path: Path):
        other = tmp_path / "other_content"
        cfg = AppConfig(root=project,
                        overrides={"content": str(other)})
        assert cfg.snapshot.content == other.resolve()

    def test_path_list_default(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.snapshot.sources == [(project / "data" / "sources.json").resolve()]

    def test_path_list_override(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"sources": "a.json"})
        assert cfg.snapshot.export_config is not None
        assert cfg.snapshot.sources == [(project / "a.json").resolve()]

    def test_kebab_export_config(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"export-config": "a.json"})
        assert cfg.snapshot.export_config == [(project / "a.json").resolve()]

    def test_nested_kebab_export_warm(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"export.warm-images": "false"})
        assert cfg.snapshot.export.warm_images is False

    def test_path_optional_log_file(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.snapshot.log.file is None
        cfg = AppConfig(root=project,
                        overrides={"log.file": "x.log"})
        assert cfg.snapshot.log.file == (project / "x.log").resolve()


# --------------------------------------------------------------------------- #
# server.auth.asking-code（人工核对码）
# --------------------------------------------------------------------------- #

class TestAskingCode:

    def test_defaults(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.snapshot.server.auth.asking_code.length == 6
        assert cfg.snapshot.server.auth.asking_code.shown_in_console is True

    def test_length_override(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.length": "8"})
        assert cfg.snapshot.server.auth.asking_code.length == 8

    def test_length_zero_disables(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.length": "0"})
        assert cfg.snapshot.server.auth.asking_code.length == 0

    def test_negative_length_falls_back(self, project: Path):
        """越界值不再让程序起不来：告警 + 回落（钳制值 0）。"""
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.length": "-1"})
        assert cfg.snapshot.server.auth.asking_code.length == 0
        assert "server.auth.asking-code.length" in _problems(cfg)
        assert "不能小于 0" in _problems(cfg)

    def test_max_length_ok(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.length": str(ASKING_CODE_MAX_LEN)})
        assert cfg.snapshot.server.auth.asking_code.length == ASKING_CODE_MAX_LEN

    def test_too_large_length_falls_back(self, project: Path):
        """离谱位数（如 1145141919810）不致崩：告警 + 回落（上限 64）。"""
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.length": "1145141919810"})
        assert cfg.snapshot.server.auth.asking_code.length == ASKING_CODE_MAX_LEN
        assert "不能大于 64" in _problems(cfg)

    def test_shown_in_console(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.asking-code.shown-in-console": "false"})
        assert cfg.snapshot.server.auth.asking_code.shown_in_console is False

    def test_from_config_file(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"server": {"auth": {"asking-code": {
                "length": 4, "shown-in-console": False}}}}),
            encoding="utf-8")
        cfg = AppConfig(root=project)
        assert cfg.snapshot.server.auth.asking_code.length == 4
        assert cfg.snapshot.server.auth.asking_code.shown_in_console is False


# --------------------------------------------------------------------------- #
# server.auth.token-ttl / token-max-ttl（token 单次有效期与续期上限）
# --------------------------------------------------------------------------- #

class TestTokenTtl:

    def test_defaults(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.snapshot.server.auth.token_ttl == 86400      # 24 小时
        assert cfg.snapshot.server.auth.token_max_ttl == 2592000

    def test_overrides(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.token-ttl": "60",
            "server.auth.token-max-ttl": "600",
        })
        assert cfg.snapshot.server.auth.token_ttl == 60
        assert cfg.snapshot.server.auth.token_max_ttl == 600

    def test_zero_means_no_expiry_and_no_cap(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.token-ttl": "0",
            "server.auth.token-max-ttl": "0",
        })
        assert cfg.snapshot.server.auth.token_ttl == 0
        assert cfg.snapshot.server.auth.token_max_ttl == 0

    def test_negative_ttl_falls_back(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"server.auth.token-ttl": "-1"})
        assert cfg.snapshot.server.auth.token_ttl == 0
        assert "server.auth.token-ttl" in _problems(cfg)
        assert "不能小于 0" in _problems(cfg)

    def test_negative_max_ttl_falls_back(self, project: Path):
        cfg = AppConfig(root=project,
                        overrides={"server.auth.token-max-ttl": "-1"})
        assert cfg.snapshot.server.auth.token_max_ttl == 0
        assert "server.auth.token-max-ttl" in _problems(cfg)

    def test_non_integer_falls_back_to_default(self, project: Path):
        """文本解不出整数 → 没有替代值 → 回落字段默认值。"""
        cfg = AppConfig(root=project,
                        overrides={"server.auth.token-ttl": "soon"})
        assert cfg.snapshot.server.auth.token_ttl == 86400
        assert "server.auth.token-ttl" in _problems(cfg)

    def test_from_config_file(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"server": {"auth": {
                "token-ttl": 120, "token-max-ttl": 3600}}}),
            encoding="utf-8")
        cfg = AppConfig(root=project)
        assert cfg.snapshot.server.auth.token_ttl == 120
        assert cfg.snapshot.server.auth.token_max_ttl == 3600

    def test_cookie_days_still_independent(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "server.auth.cookie-days": "7",
            "server.auth.token-ttl": "60",
        })
        assert cfg.snapshot.server.auth.cookie_days == 7
        assert cfg.snapshot.server.auth.token_ttl == 60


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


class TestSourceBoolParsing:
    """sources.json 的布尔键：带引号的 `"false"` 不能反向变 True。"""

    def test_quoted_false_is_false(self):
        from src.core.config import source_from_item
        info = source_from_item({"id": "s", "parallel": "false"})
        assert info.parallel is False

    def test_real_bool_untouched(self):
        from src.core.config import source_from_item
        info = source_from_item({"id": "s", "parallel": True})
        assert info.parallel is True

    def test_string_truthy_forms(self):
        from src.core.config import source_from_item
        assert source_from_item({"id": "s", "parallel": "yes"}).parallel \
            is True
        assert source_from_item({"id": "s", "parallel": "0"}).parallel \
            is False


class TestSourceFields:
    """tags / update_policy / version 的解析口径。"""

    def test_defaults(self):
        from src.core.config import UpdatePolicy, source_from_item
        info = source_from_item({"id": "s"})
        assert info.tags == []
        assert info.version == 0
        assert info.update_policy == UpdatePolicy()

    def test_tags_use_source_namespace(self):
        from src.core.config import source_from_item
        from src.core.identifier import Identifier
        info = source_from_item({"id": "s", "tags": ["default",
                                                     "builtin:other"]},
                                namespace="plug")
        assert info.tags == [Identifier("plug", "default"),
                             Identifier.builtin("other")]

    def test_duplicate_tags_collapse(self):
        from src.core.config import source_from_item
        info = source_from_item({"id": "s", "tags": ["default", "default"]})
        assert len(info.tags) == 1

    def test_invalid_tags_raise(self):
        from src.core.config import SourceConfigError, source_from_item
        with pytest.raises(SourceConfigError, match="tag 非法"):
            source_from_item({"id": "s", "tags": ["a*b"]})
        with pytest.raises(SourceConfigError, match="必须是数组"):
            source_from_item({"id": "s", "tags": "default"})

    def test_update_policy_values(self):
        from src.core.config import source_from_item
        info = source_from_item({"id": "s", "update_policy": {
            "interval": 3600, "minimal_interval": 60.5,
            "timeout": -5, "max_failures": 3}})
        assert info.update_policy.interval == 3600.0
        assert info.update_policy.minimal_interval == 60.5
        assert info.update_policy.timeout == 0.0        # 负数归零
        assert info.update_policy.max_failures == 3

    def test_update_policy_non_object_is_default(self):
        from src.core.config import UpdatePolicy, source_from_item
        info = source_from_item({"id": "s", "update_policy": "nope"})
        assert info.update_policy == UpdatePolicy()

    def test_version_clamped_and_parsed(self):
        from src.core.config import source_from_item
        assert source_from_item({"id": "s", "version": -1}).version == 0
        assert source_from_item({"id": "s", "version": "2"}).version == 2
        assert source_from_item({"id": "s", "version": "x"}).version == 0


# --------------------------------------------------------------------------- #
# 命名：ns:bare（数据源 / 导出格式 / --override 同一套）
# --------------------------------------------------------------------------- #

def _write_formats(tmp_path: Path, items: list) -> Path:
    p = tmp_path / "data" / "exports.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return p


class TestFormatNaming:
    def test_missing_id_mentions_migration(self, tmp_path: Path):
        with pytest.raises(FormatConfigError, match="缺少 id"):
            load_formats([_write_formats(tmp_path, [{"name": "txt"}])])

    def test_bare_name_normalized_to_builtin(self, tmp_path: Path):
        fmts = load_formats([_write_formats(tmp_path, [{"id": "txt"}])])
        assert fmts[0]["id"] == "builtin:txt"

    def test_qualified_name_kept(self, tmp_path: Path):
        fmts = load_formats([_write_formats(
            tmp_path, [{"id": "sudugu:book"}])])
        assert fmts[0]["id"] == "sudugu:book"

    def test_pipeline_normalized(self, tmp_path: Path):
        fmts = load_formats([_write_formats(
            tmp_path, [{"id": "t", "pipeline": ["export-files"]}])])
        assert _fmt_steps(fmts[0]) == [{"module": "export-files",
                                        "params": {}}]

    def test_normalize_uses_given_namespace(self):
        """插件格式：裸名按插件命名空间补齐。"""
        fmts = normalize_formats([{"id": "book", "pipeline": ["x"]}],
                                 namespace="sudugu")
        assert fmts[0]["id"] == "sudugu:book"

    def test_invalid_name(self, tmp_path: Path):
        with pytest.raises(FormatConfigError):
            load_formats([_write_formats(tmp_path, [{"id": "a!b"}])])

    def test_find_format_spellings(self, tmp_path: Path):
        fmts = load_formats([_write_formats(
            tmp_path, [{"id": "builtin:txt"}])])
        assert find_format(fmts, "txt") is fmts[0]
        assert find_format(fmts, "builtin:txt") is fmts[0]
        assert find_format(fmts, "TXT") is None        # 大小写敏感
        assert find_format(fmts, "nope") is None

    def test_find_format_plugin_namespace(self):
        fmts = normalize_formats([{"id": "book"}], namespace="sudugu")
        assert find_format(fmts, "sudugu:book") is fmts[0]
        assert find_format(fmts, "builtin:book") is None


class TestSourceNaming:
    def test_missing_id_mentions_migration(self):
        """缺 ``id`` 时要说清怎么改 —— 旧 ``name`` 不再作标识，静默接受的表现
        是「数据源全没了」，所以必须显式报错。"""
        with pytest.raises(SourceConfigError, match="缺少 id"):
            source_from_item({"name": "old-style", "path": "X/"})

    def test_bare_name_uses_default_namespace(self):
        info = source_from_item({"id": "lzjluzijie"},
                                namespace="lgqm.halu.lu")
        assert info.namespace == "lgqm.halu.lu"
        assert info.id == "lzjluzijie"
        assert info.qualified_name == "lgqm.halu.lu:lzjluzijie"

    def test_name_may_carry_namespace(self):
        """名字里写了 ns:bare 就以它为准（与导出格式同一套命名）。"""
        info = source_from_item({"id": "builtin:foo"}, namespace="plug")
        assert info.namespace == "builtin"
        assert info.id == "foo"

    def test_invalid_name(self):
        with pytest.raises(SourceConfigError):
            source_from_item({"id": "a!b"})


def _fmt_steps(fmt: FormatItem) -> list[dict]:
    """格式的管线步骤：``pipeline`` 可空、步骤可为裸模块名 → 只留 dict。"""
    return [s for s in (fmt.get("pipeline") or []) if isinstance(s, dict)]


class TestOverrideNaming:
    """``-f`` 与 ``--override NAME$…`` 两处写同一个名字：按标识比较。"""

    @staticmethod
    def _rules(spec: str):
        """命令行口径：解析 + 按命令上下文补 export 类别。"""
        return cli_rules([_override_type(spec)], "export")

    def test_module_ref_bare_in_pipeline(self):
        fmt: FormatItem = {"id": "builtin:docx", "pipeline": [
            {"module": "docx-render", "params": {}},
            {"module": "builtin:export-files", "params": {}}]}
        out = apply_format_rules(
            fmt, self._rules("builtin:docx@docx-render$size_pt=10"),
            all_names=("builtin:docx",))
        assert _fmt_steps(out)[0]["params"]["size_pt"] == 10
        assert _fmt_steps(fmt)[0]["params"] == {}       # 不就地改

    def test_module_ref_qualified_in_pipeline(self):
        fmt: FormatItem = {"id": "builtin:docx", "pipeline": [
            {"module": "builtin:docx-render", "params": {}}]}
        out = apply_format_rules(
            fmt, self._rules("builtin:docx@builtin:docx-render$size_pt=10"),
            all_names=("builtin:docx",))
        assert _fmt_steps(out)[0]["params"]["size_pt"] == 10

    def test_group_key_bare_hits_qualified_format(self):
        fmt: FormatItem = {"id": "builtin:txt", "pipeline": [
            {"module": "builtin:txt-render", "params": {"encoding": "utf-8"}}]}
        out = apply_format_rules(fmt, self._rules("txt$encoding=gbk"),
                                 all_names=("builtin:txt",))
        assert _fmt_steps(out)[0]["params"]["encoding"] == "gbk"


class TestTasksConfig:
    def test_defaults(self, project: Path):
        cfg = AppConfig(root=project)
        assert cfg.snapshot.tasks.dir == (project / "tasks").resolve()
        assert cfg.snapshot.tasks.task_ttl == 1800
        assert cfg.snapshot.tasks.max_tasks == 200
        assert cfg.snapshot.tasks.stale_after == 3600
        assert cfg.snapshot.tasks.log_limit == 200
        assert cfg.snapshot.tasks.product_ttl == 86400
        assert cfg.snapshot.tasks.web_product_ttl == 7200
        assert cfg.snapshot.tasks.product_max_size == 2147483648
        assert cfg.snapshot.tasks.orphan_grace == 3600
        assert cfg.snapshot.tasks.sweep_interval == 600

    def test_nested_keys(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "tasks.dir": "var/tasks",
            "tasks.product-ttl": "60",
            "tasks.web-product-ttl": "30",
            "tasks.product-max-size": "1024",
            "tasks.sweep-interval": "5",
        })
        assert cfg.snapshot.tasks.dir == (project / "var" / "tasks").resolve()
        assert cfg.snapshot.tasks.product_ttl == 60
        assert cfg.snapshot.tasks.web_product_ttl == 30
        assert cfg.snapshot.tasks.product_max_size == 1024
        assert cfg.snapshot.tasks.sweep_interval == 5

    def test_tasks_section_not_object_falls_back(self, project: Path):
        """段写成标量：告警 + 忽略该段（tasks 回落默认），不再报错。"""
        (project / "data" / "config.json").write_text(
            '{"tasks": "tasks"}', encoding="utf-8")
        cfg = AppConfig(root=project)
        assert cfg.snapshot.tasks.dir == (project / "tasks").resolve()
        assert "tasks 必须是对象" in _problems(cfg)

    def test_bare_tasks_key_rejected(self, project: Path):
        with pytest.raises(ValueError, match="未知的 -c 键"):
            AppConfig(root=project, overrides={"tasks": "x"})

    def test_negative_falls_back(self, project: Path):
        cfg = AppConfig(root=project, overrides={"tasks.product-ttl": "-1"})
        assert cfg.snapshot.tasks.product_ttl == 0
        assert "不能小于 0" in _problems(cfg)

    def test_zero_means_disabled_or_unlimited(self, project: Path):
        cfg = AppConfig(root=project, overrides={
            "tasks.task-ttl": "0",
            "tasks.max-tasks": "0",
            "tasks.product-ttl": "0",
            "tasks.product-max-size": "0",
            "tasks.sweep-interval": "0",
        })
        assert cfg.snapshot.tasks.task_ttl == 0
        assert cfg.snapshot.tasks.max_tasks == 0
        assert cfg.snapshot.tasks.product_ttl == 0
        assert cfg.snapshot.tasks.product_max_size == 0
        assert cfg.snapshot.tasks.sweep_interval == 0


class TestSectionShape:
    """已知顶层段必须是对象；未知段继续放行（已知键宽容）。"""

    @pytest.mark.parametrize("section", ["plugin", "log", "server",
                                        "export", "tasks", "type"])
    def test_section_not_object_falls_back(self, project: Path, section: str):
        (project / "data" / "config.json").write_text(
            json.dumps({section: "x"}), encoding="utf-8")
        cfg = AppConfig(root=project)
        assert f"{section} 必须是对象" in _problems(cfg)

    def test_unknown_section_warns(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"unknown-section": "x"}), encoding="utf-8")
        cfg = AppConfig(root=project)
        assert "unknown-section 是未知配置键" in _problems(cfg)


class TestUnknownKeys:
    """未知键：告警 + 忽略（键树来自 FIELDS）。"""

    def test_unknown_top_level_key_warns(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"contnet": "x"}), encoding="utf-8")
        cfg = AppConfig(root=project)
        assert "contnet 是未知配置键" in _problems(cfg)
        assert "是否想输入：content" in _problems(cfg)

    def test_unknown_nested_key_warns(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"log": {"lvl": "DEBUG"}}), encoding="utf-8")
        cfg = AppConfig(root=project)
        assert "log.lvl 是未知配置键" in _problems(cfg)
        assert cfg.snapshot.log.level == "INFO"

    def test_injected_root_not_reported(self, project: Path):
        """-Droot 不是配置键，不算未知键。"""
        cfg = AppConfig(root=project, overrides={"root": str(project)})
        assert "未知配置键" not in _problems(cfg)

    def test_injected_path_does_not_silence_section(self, project: Path):
        """排除的是「注入的那个键」，不是整个段：type 段里的错字照样报。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"type": {"modee": "productive"}}), encoding="utf-8")
        cfg = AppConfig(root=project, overrides={"type.mode": "productive"})
        assert "type.modee 是未知配置键" in _problems(cfg)


class TestValueFallback:
    """值形态不对：告警 + 回落，不抛错 —— 配置写错不该让程序起不来。"""

    def test_override_replaces_broken_section(self, project: Path):
        """文件里该段不是对象：命令行覆盖优先，不崩；形态问题要留痕。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"plugin": "sb"}), encoding="utf-8")
        cfg = AppConfig(root=project, overrides={"plugin.enabled": "false"})
        assert cfg.snapshot.plugin.enabled is False
        assert "plugin 不是对象" in _problems(cfg)

    def test_content_number_falls_back(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"content": 123}), encoding="utf-8")
        cfg = AppConfig(root=project)
        assert cfg.snapshot.content == (project / "content").resolve()
        assert "需要路径字符串" in _problems(cfg)

    def test_bool_text_falls_back(self, project: Path):
        """JSON 里布尔就该是布尔（"true" 是字符串）：告警 + 回落默认。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"plugin": {"enabled": "true"}}), encoding="utf-8")
        cfg = AppConfig(root=project)
        assert cfg.snapshot.plugin.enabled is True
        assert "需要布尔值" in _problems(cfg)

    def test_bad_auth_groups_fall_back(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"server": {"auth": {"groups": {"x": {}}}}}),
            encoding="utf-8")
        cfg = AppConfig(root=project)
        assert "x" not in cfg.snapshot.server.auth.groups
        assert "server.auth.groups" in _problems(cfg)

    def test_bad_type_mode_falls_back(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"type": {"mode": "nope"}}), encoding="utf-8")
        cfg = AppConfig(root=project)
        assert cfg.snapshot.type.mode == "productive"
        assert "type.mode" in _problems(cfg)


class TestBootKeys:
    """引导键（`-D` 专用）：`-c` 的「可用」提示里不列它们。"""

    def test_unknown_key_hint_excludes_boot_keys(self, project: Path):
        with pytest.raises(ValueError) as ei:
            AppConfig(root=project, overrides={"log.levels": "DEBUG"})
        msg = str(ei.value)
        assert "未知的 -c 键" in msg
        assert "type.mode" not in msg          # 引导键不进「可用」列表
        assert "、root" not in msg and "、data" not in msg

    def test_boot_keys_align_with_typecheck(self):
        """引导键清单必须与 typecheck 一致（防两处漂移）。"""
        from src.core.config import _BOOT_KEYS
        from src.typecheck import CLI_MODE_KEY, CLI_STRICT_KEY
        assert set(_BOOT_KEYS) == {"root", "data",
                                   CLI_MODE_KEY, CLI_STRICT_KEY,
                                   "config.fail-fast"}


class TestFailFast:
    """``-Dconfig.fail-fast=true``：配置问题汇总后报错退出（一次看全）。"""

    def test_unknown_key_raises(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"contnet": "x"}), encoding="utf-8")
        with pytest.raises(ValueError) as ei:
            AppConfig(root=project, overrides={"config.fail-fast": "true"})
        assert "contnet" in str(ei.value)

    def test_value_error_raises(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"content": 123}), encoding="utf-8")
        with pytest.raises(ValueError) as ei:
            AppConfig(root=project, overrides={"config.fail-fast": "true"})
        assert "需要路径字符串" in str(ei.value)

    def test_strict_text_has_no_fallback_wording(self, project: Path):
        """严格模式不回落：文案里不该出现「回落为」。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"content": 123}), encoding="utf-8")
        with pytest.raises(ValueError) as ei:
            AppConfig(root=project, overrides={"config.fail-fast": "true"})
        assert "回落为" not in str(ei.value)

    def test_strict_emits_no_warning(self, project: Path):
        """严格模式只报一次（异常里），不再逐条告警。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"contnet": "x"}), encoding="utf-8")
        records: list[logging.LogRecord] = []
        handler = _collect(records)
        logger = logging.getLogger("reader.config")
        logger.addHandler(handler)
        try:
            with pytest.raises(ValueError):
                AppConfig(root=project, overrides={"config.fail-fast": "true"})
        finally:
            logger.removeHandler(handler)
        assert not records

    def test_problems_are_aggregated(self, project: Path):
        """一次看全：多个问题都列出来，不是首条即停。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"contnet": "x", "log": {"lvl": "DEBUG"}}),
            encoding="utf-8")
        with pytest.raises(ValueError) as ei:
            AppConfig(root=project, overrides={"config.fail-fast": "true"})
        msg = str(ei.value)
        assert "contnet" in msg and "log.lvl" in msg

    def test_clean_config_passes(self, project: Path):
        AppConfig(root=project, overrides={"config.fail-fast": "true"})


class TestProblemReporting:
    """诊断的输出：AppConfig 只收集，Session 在日志就绪后逐条告警。"""

    def test_session_reports_problems(self, project: Path):
        from src.core.session import Session
        (project / "data" / "config.json").write_text(
            json.dumps({"contnet": "x"}), encoding="utf-8")
        cfg = AppConfig(root=project)
        records: list[logging.LogRecord] = []
        handler = _collect(records)
        logger = logging.getLogger("reader.config")
        logger.addHandler(handler)
        try:
            Session(cfg, configure_logging=False)
        finally:
            logger.removeHandler(handler)
        assert any("contnet" in r.getMessage() for r in records)

    def test_clean_config_reports_nothing(self, project: Path):
        from src.core.session import Session
        cfg = AppConfig(root=project)
        records: list[logging.LogRecord] = []
        handler = _collect(records)
        logger = logging.getLogger("reader.config")
        logger.addHandler(handler)
        try:
            Session(cfg, configure_logging=False)
        finally:
            logger.removeHandler(handler)
        assert not records