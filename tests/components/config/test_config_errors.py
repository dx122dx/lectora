# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""AppConfig 诊断：未知键 / 结构形状 / 取值回退 / fail-fast。"""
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




class TestSectionShape:
    """已知顶层段必须是对象；未知段继续放行（已知键宽容）。"""

    @pytest.mark.parametrize("section", ["plugin", "log", "server",
                                        "export", "tasks"])
    def test_section_not_object_falls_back(self, project: Path, section: str):
        (project / "data" / "config.json").write_text(
            json.dumps({section: "x"}), encoding="utf-8")
        cfg = make_config(root=project)
        assert f"{section} 必须是对象" in _problems(cfg)

    def test_unknown_section_warns(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"unknown-section": "x"}), encoding="utf-8")
        cfg = make_config(root=project)
        assert "unknown-section 是未知配置键" in _problems(cfg)


class TestUnknownKeys:
    """未知键：告警 + 忽略（键树来自 FIELDS）。"""

    def test_unknown_top_level_key_warns(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"contnet": "x"}), encoding="utf-8")
        cfg = make_config(root=project)
        assert "contnet 是未知配置键" in _problems(cfg)
        assert "是否想输入：content" in _problems(cfg)

    def test_unknown_nested_key_warns(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"log": {"lvl": "DEBUG"}}), encoding="utf-8")
        cfg = make_config(root=project)
        assert "log.lvl 是未知配置键" in _problems(cfg)
        assert cfg.snapshot.log.level == "INFO"

    def test_boot_root_not_reported(self, project: Path):
        """-Droot 不是配置键，不进 raw，也不算未知键。"""
        cfg = make_config(root=project)
        assert "未知配置键" not in _problems(cfg)

    def test_injected_path_does_not_silence_section(self, project: Path):
        """排除的是「注入的那个键」，不是整个段：段里的错字照样报。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"log": {"lvl": "DEBUG"}}), encoding="utf-8")
        cfg = make_config(root=project, overrides={"log.level": "DEBUG"})
        assert "log.lvl 是未知配置键" in _problems(cfg)


class TestValueFallback:
    """值形态不对：告警 + 回落，不抛错 —— 配置写错不该让程序起不来。"""

    def test_override_replaces_broken_section(self, project: Path):
        """文件里该段不是对象：命令行覆盖优先，不崩；形态问题要留痕。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"plugin": "sb"}), encoding="utf-8")
        cfg = make_config(root=project, overrides={"plugin.enabled": "false"})
        assert cfg.snapshot.plugin.enabled is False
        assert "plugin 不是对象" in _problems(cfg)

    def test_content_number_falls_back(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"content": 123}), encoding="utf-8")
        cfg = make_config(root=project)
        assert cfg.snapshot.content == (project / "content").resolve()
        assert "需要路径字符串" in _problems(cfg)

    def test_bool_text_falls_back(self, project: Path):
        """JSON 里布尔就该是布尔（"true" 是字符串）：告警 + 回落默认。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"plugin": {"enabled": "true"}}), encoding="utf-8")
        cfg = make_config(root=project)
        assert cfg.snapshot.plugin.enabled is True
        assert "需要布尔值" in _problems(cfg)

    def test_bad_auth_groups_fall_back(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"server": {"auth": {"groups": {"x": {}}}}}),
            encoding="utf-8")
        cfg = make_config(root=project)
        assert "x" not in cfg.snapshot.server.auth.groups
        assert "server.auth.groups" in _problems(cfg)

class TestBootKeys:
    """引导键不属于配置键：`-c` 的「可用」提示里不列它们。"""

    def test_unknown_key_hint_excludes_boot_keys(self, project: Path):
        with pytest.raises(ValueError) as ei:
            make_config(root=project, overrides={"log.levels": "DEBUG"})
        msg = str(ei.value)
        assert "未知的 -c 键" in msg
        assert "、root" not in msg and "、data" not in msg


class TestFailFast:
    """``-Dconfig.fail-fast=true``：配置问题汇总后报错退出（一次看全）。

    判定在 ``ConfigComponent`` 里（装载器只产出诊断），所以走 Session 构造。
    """

    def test_unknown_key_raises(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"contnet": "x"}), encoding="utf-8")
        with pytest.raises(ValueError) as ei:
            make_session(root=project, overrides={"config.fail-fast": "true"})
        assert "contnet" in str(ei.value)

    def test_value_error_raises(self, project: Path):
        (project / "data" / "config.json").write_text(
            json.dumps({"content": 123}), encoding="utf-8")
        with pytest.raises(ValueError) as ei:
            make_session(root=project, overrides={"config.fail-fast": "true"})
        assert "需要路径字符串" in str(ei.value)

    def test_strict_text_has_no_fallback_wording(self, project: Path):
        """严格模式不回落：文案里不该出现「回落为」。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"content": 123}), encoding="utf-8")
        with pytest.raises(ValueError) as ei:
            make_session(root=project, overrides={"config.fail-fast": "true"})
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
                make_session(root=project,
                             overrides={"config.fail-fast": "true"})
        finally:
            logger.removeHandler(handler)
        assert not records

    def test_problems_are_aggregated(self, project: Path):
        """一次看全：多个问题都列出来，不是首条即停。"""
        (project / "data" / "config.json").write_text(
            json.dumps({"contnet": "x", "log": {"lvl": "DEBUG"}}),
            encoding="utf-8")
        with pytest.raises(ValueError) as ei:
            make_session(root=project, overrides={"config.fail-fast": "true"})
        msg = str(ei.value)
        assert "contnet" in msg and "log.lvl" in msg

    def test_clean_config_passes(self, project: Path):
        make_session(root=project, overrides={"config.fail-fast": "true"})


class TestProblemReporting:
    """诊断的输出：AppConfig 只收集，Session 在日志就绪后逐条告警。"""

    def test_session_reports_problems(self, project: Path):
        from lectora.core.session import Session
        (project / "data" / "config.json").write_text(
            json.dumps({"contnet": "x"}), encoding="utf-8")
        records: list[logging.LogRecord] = []
        handler = _collect(records)
        logger = logging.getLogger("reader.config")
        logger.addHandler(handler)
        try:
            make_session(project)
        finally:
            logger.removeHandler(handler)
        assert any("contnet" in r.getMessage() for r in records)

    def test_clean_config_reports_nothing(self, project: Path):
        from lectora.core.session import Session
        records: list[logging.LogRecord] = []
        handler = _collect(records)
        logger = logging.getLogger("reader.config")
        logger.addHandler(handler)
        try:
            make_session(project)
        finally:
            logger.removeHandler(handler)
        assert not records