# 由 tools/gen_schema_stub.py 生成，勿手改。
from __future__ import annotations

from pathlib import Path
from typing import Any, Final, Optional

from lectora.core.util.config import ConfigSchema


class BootSnapshot:
    root: Path
    data: Path
    config_file: Optional[Path]
    type_mode: Optional[str]
    type_strict: Optional[bool]
    config_fail_fast: bool


boot_schema: Final[ConfigSchema[BootSnapshot]]
