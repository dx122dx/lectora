# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
# 由 tools/gen_schema_stub.py 生成，勿手改。
from __future__ import annotations

from pathlib import Path
from typing import Any, Final, Optional

from lectora.utils.config import ConfigSchema


class BootSnapshot:
    root: Path
    data: Path
    config_file: Optional[Path]
    config_fail_fast: bool


boot_schema: Final[ConfigSchema[BootSnapshot]]
