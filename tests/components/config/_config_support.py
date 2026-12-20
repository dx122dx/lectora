# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""config 测试的共享装置：项目 fixture 与诊断/日志辅助。"""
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
