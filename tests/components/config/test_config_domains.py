# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""AppConfig 各域字段：asking-code / token-ttl / source / format / tasks。"""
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
# server.auth.asking-code（人工核对码）
# --------------------------------------------------------------------------- #

class TestAskingCode:

    def test_defaults(self, project: Path):
        cfg = make_config(root=project)
        assert cfg.snapshot.server.auth.asking_code.length == 6
        assert cfg.snapshot.server.auth.asking_code.shown_in_console is True

    def test_length_override(self, project: Path):
        cfg = make_config(root=project, overrides={
            "server.auth.asking-code.length": "8"})
        assert cfg.snapshot.server.auth.asking_code.length == 8

    def test_length_zero_disables(self, project: Path):
        cfg = make_config(root=project, overrides={
            "server.auth.asking-code.length": "0"})
        assert cfg.snapshot.server.auth.asking_code.length == 0

    def test_negative_length_falls_back(self, project: Path):
        """越界值不再让程序起不来：告警 + 回落（钳制值 0）。"""
        cfg = make_config(root=project, overrides={
            "server.auth.asking-code.length": "-1"})
        assert cfg.snapshot.server.auth.asking_code.length == 0
        assert "server.auth.asking-code.length" in _problems(cfg)
        assert "不能小于 0" in _problems(cfg)

    def test_max_length_ok(self, project: Path):
        cfg = make_config(root=project, overrides={
            "server.auth.asking-code.length": str(ASKING_CODE_MAX_LEN)})
        assert cfg.snapshot.server.auth.asking_code.length == ASKING_CODE_MAX_LEN

    def test_too_large_length_falls_back(self, project: Path):
        """离谱位数（如 1145141919810）不致崩：告警 + 回落（上限 64）。"""
        cfg = make_config(root=project, overrides={
            "server.auth.asking-code.length": "1145141919810"})
        assert cfg.snapshot.server.auth.asking_code.length == ASKING_CODE_MAX_LEN
        assert "不能大于 64" in _problems(cfg)

    def test_shown_in_console(self, project: Path):
        cfg = make_config(root=project, overrides={
            "server.auth.asking-code.shown-in-console": "false"})
        assert cfg.snapshot.server.auth.asking_code.shown_in_console is False

    def test_from_config_file(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"server": {"auth": {"asking-code": {
                "length": 4, "shown-in-console": False}}}}),
            encoding="utf-8")
        cfg = make_config(root=project)
        assert cfg.snapshot.server.auth.asking_code.length == 4
        assert cfg.snapshot.server.auth.asking_code.shown_in_console is False


# --------------------------------------------------------------------------- #
# server.auth.token-ttl / token-max-ttl（token 单次有效期与续期上限）
# --------------------------------------------------------------------------- #

class TestTokenTtl:

    def test_defaults(self, project: Path):
        cfg = make_config(root=project)
        assert cfg.snapshot.server.auth.token_ttl == 86400      # 24 小时
        assert cfg.snapshot.server.auth.token_max_ttl == 2592000

    def test_overrides(self, project: Path):
        cfg = make_config(root=project, overrides={
            "server.auth.token-ttl": "60",
            "server.auth.token-max-ttl": "600",
        })
        assert cfg.snapshot.server.auth.token_ttl == 60
        assert cfg.snapshot.server.auth.token_max_ttl == 600

    def test_zero_means_no_expiry_and_no_cap(self, project: Path):
        cfg = make_config(root=project, overrides={
            "server.auth.token-ttl": "0",
            "server.auth.token-max-ttl": "0",
        })
        assert cfg.snapshot.server.auth.token_ttl == 0
        assert cfg.snapshot.server.auth.token_max_ttl == 0

    def test_negative_ttl_falls_back(self, project: Path):
        cfg = make_config(root=project,
                        overrides={"server.auth.token-ttl": "-1"})
        assert cfg.snapshot.server.auth.token_ttl == 0
        assert "server.auth.token-ttl" in _problems(cfg)
        assert "不能小于 0" in _problems(cfg)

    def test_negative_max_ttl_falls_back(self, project: Path):
        cfg = make_config(root=project,
                        overrides={"server.auth.token-max-ttl": "-1"})
        assert cfg.snapshot.server.auth.token_max_ttl == 0
        assert "server.auth.token-max-ttl" in _problems(cfg)

    def test_non_integer_falls_back_to_default(self, project: Path):
        """文本解不出整数 → 没有替代值 → 回落字段默认值。"""
        cfg = make_config(root=project,
                        overrides={"server.auth.token-ttl": "soon"})
        assert cfg.snapshot.server.auth.token_ttl == 86400
        assert "server.auth.token-ttl" in _problems(cfg)

    def test_from_config_file(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"server": {"auth": {
                "token-ttl": 120, "token-max-ttl": 3600}}}),
            encoding="utf-8")
        cfg = make_config(root=project)
        assert cfg.snapshot.server.auth.token_ttl == 120
        assert cfg.snapshot.server.auth.token_max_ttl == 3600

    def test_cookie_days_still_independent(self, project: Path):
        cfg = make_config(root=project, overrides={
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
            make_config(root=project, overrides={"nope": "x"})
        assert "未知的 -c 键" in str(ei.value)

    def test_unknown_nested(self, project: Path):
        with pytest.raises(ValueError):
            make_config(root=project,
                      overrides={"plugin.no-such": "x"})

    def test_empty_key(self, project: Path):
        with pytest.raises(ValueError):
            make_config(root=project, overrides={"": "x"})


class TestSourceBoolParsing:
    """sources.json 的布尔键：带引号的 `"false"` 不能反向变 True。"""

    def test_quoted_false_is_false(self):
        from lectora.components.catalog import source_from_item
        info = source_from_item({"id": "s", "parallel": "false"})
        assert info.parallel is False

    def test_real_bool_untouched(self):
        from lectora.components.catalog import source_from_item
        info = source_from_item({"id": "s", "parallel": True})
        assert info.parallel is True

    def test_string_truthy_forms(self):
        from lectora.components.catalog import source_from_item
        assert source_from_item({"id": "s", "parallel": "yes"}).parallel \
            is True
        assert source_from_item({"id": "s", "parallel": "0"}).parallel \
            is False


class TestSourceFields:
    """tags / update_policy / version 的解析口径。"""

    def test_defaults(self):
        from lectora.components.catalog import UpdatePolicy, source_from_item
        info = source_from_item({"id": "s"})
        assert info.tags == []
        assert info.version == 0
        assert info.update_policy == UpdatePolicy()

    def test_tags_use_source_namespace(self):
        from lectora.components.catalog import source_from_item
        from lectora.utils.identifier import Identifier
        info = source_from_item({"id": "s", "tags": ["default",
                                                     "builtin:other"]},
                                namespace="plug")
        assert info.tags == [Identifier("plug", "default"),
                             Identifier.builtin("other")]

    def test_duplicate_tags_collapse(self):
        from lectora.components.catalog import source_from_item
        info = source_from_item({"id": "s", "tags": ["default", "default"]})
        assert len(info.tags) == 1

    def test_invalid_tags_raise(self):
        from lectora.components.catalog import SourceConfigError, source_from_item
        with pytest.raises(SourceConfigError, match="tag 非法"):
            source_from_item({"id": "s", "tags": ["a*b"]})
        with pytest.raises(SourceConfigError, match="必须是数组"):
            source_from_item({"id": "s", "tags": "default"})

    def test_update_policy_values(self):
        from lectora.components.catalog import source_from_item
        info = source_from_item({"id": "s", "update_policy": {
            "interval": 3600, "minimal_interval": 60.5,
            "timeout": -5, "max_failures": 3}})
        assert info.update_policy.interval == 3600.0
        assert info.update_policy.minimal_interval == 60.5
        assert info.update_policy.timeout == 0.0        # 负数归零
        assert info.update_policy.max_failures == 3

    def test_update_policy_non_object_is_default(self):
        from lectora.components.catalog import UpdatePolicy, source_from_item
        info = source_from_item({"id": "s", "update_policy": "nope"})
        assert info.update_policy == UpdatePolicy()

    def test_version_clamped_and_parsed(self):
        from lectora.components.catalog import source_from_item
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
        cfg = make_config(root=project)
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
        cfg = make_config(root=project, overrides={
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
        cfg = make_config(root=project)
        assert cfg.snapshot.tasks.dir == (project / "tasks").resolve()
        assert "tasks 必须是对象" in _problems(cfg)

    def test_bare_tasks_key_rejected(self, project: Path):
        with pytest.raises(ValueError, match="未知的 -c 键"):
            make_config(root=project, overrides={"tasks": "x"})

    def test_negative_falls_back(self, project: Path):
        cfg = make_config(root=project, overrides={"tasks.product-ttl": "-1"})
        assert cfg.snapshot.tasks.product_ttl == 0
        assert "不能小于 0" in _problems(cfg)

    def test_zero_means_disabled_or_unlimited(self, project: Path):
        cfg = make_config(root=project, overrides={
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
