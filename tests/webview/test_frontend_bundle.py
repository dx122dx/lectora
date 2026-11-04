# -*- coding: utf-8 -*-
"""前端结构的机器护栏：node 冒烟（语法 + 按序载入 + 清单核对）。

无 node 的环境自动跳过：前端此时只能靠人工审查，但不该让整条流水线变红。
"""
from __future__ import annotations

import shutil
import subprocess

import pytest

from tests._paths import FIXTURES, ROOT

pytestmark = pytest.mark.e2e

_SCRIPT = FIXTURES / "frontend_smoke.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="本机无 node")
def test_frontend_scripts_load_in_order():
    """按 index.html 的顺序载入全部前端脚本：查语法、重名与漏引用。"""
    proc = subprocess.run(
        ["node", str(_SCRIPT), str(ROOT)],
        capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, (
        "前端冒烟检查未通过：" + chr(10)
        + (proc.stdout or "") + (proc.stderr or ""))
