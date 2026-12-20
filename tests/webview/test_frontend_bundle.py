# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""前端模块冒烟：入口与 import map 核对、模块图遍历、ESM 语法检查。

无 node 的环境自动跳过：前端此时只能靠静态护栏，但不该让整条流水线变红。
"""
from __future__ import annotations

import shutil
import subprocess

import pytest

from tests._paths import FIXTURES, ROOT

pytestmark = pytest.mark.e2e

_SCRIPT = FIXTURES / "frontend_smoke.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="本机无 node")
def test_frontend_modules_smoke():
    """从入口遍历模块图并逐个检查 ESM 语法（临时 .mjs，不执行）。"""
    proc = subprocess.run(
        ["node", str(_SCRIPT), str(ROOT)],
        capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, (
        "前端冒烟检查未通过：" + chr(10)
        + (proc.stdout or "") + (proc.stderr or ""))
